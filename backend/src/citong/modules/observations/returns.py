import json
from dataclasses import asdict
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import get_execution, json_value, row
from citong.modules.observations.contexts import ReturnProposal, ReturnRecord


def proposal(service, connection, execution, version):
    records = (
        connection.execute(
            text(
                f"SELECT * FROM {service.ns}.inspection_submission_items WHERE project_id=:p AND execution_id=:id AND execution_version=:v ORDER BY point_id"
            ),
            {"p": execution["project_id"], "id": execution["id"], "v": version},
        )
        .mappings()
        .all()
    )
    if len(records) != len(execution["points"]):
        raise AuthError("INSPECTION_EVIDENCE_INCOMPLETE", 409)
    authors = set()
    for item in records:
        values = (
            connection.execute(
                text(
                    f"SELECT a.actor_subject_id FROM {service.ns}.accounts a WHERE a.id IN (SELECT v.author_account_id FROM {service.ns}.observation_versions v WHERE v.project_id=:p AND v.observation_id=:o AND v.version<=:v UNION SELECT c.author_account_id FROM {service.ns}.evidence_snapshot_files f JOIN {service.ns}.evidence_captures c ON (c.project_id,c.id)=(f.project_id,f.capture_id) WHERE f.project_id=:p AND f.snapshot_id=:s UNION SELECT e.author_account_id FROM {service.ns}.evidence_snapshot_files f JOIN {service.ns}.evidence_files e ON (e.project_id,e.id)=(f.project_id,f.file_id) WHERE f.project_id=:p AND f.snapshot_id=:s UNION SELECT author_account_id FROM {service.ns}.evidence_snapshots WHERE project_id=:p AND id=:s)"
                ),
                {
                    "p": execution["project_id"],
                    "o": item["observation_id"],
                    "v": item["observation_version"],
                    "s": item["snapshot_id"],
                },
            )
            .scalars()
            .all()
        )
        authors.update(values)
    authors.add(execution["assignee_actor_id"])
    return ReturnProposal(
        execution["project_id"],
        execution["id"],
        version,
        tuple(
            (
                i["point_id"],
                i["observation_id"],
                i["observation_version"],
                i["snapshot_id"],
                i["manifest_sha256"],
            )
            for i in records
        ),
        tuple(sorted(authors, key=str)),
    )


def current_return(service, connection, execution, *, original_version=None, locked_accounts=None):
    if service.return_reader is None:
        raise AuthError("OBSERVATION_RETURN_UNAVAILABLE", 503)
    proposed = proposal(service, connection, execution, original_version or execution["version"])
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    record = service.return_reader.current(connection, proposed, now)
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    try:
        valid = (
            isinstance(record, ReturnRecord)
            and record.proposal == proposed
            and not record.revoked
            and type(record.request_record_version) is int
            and record.request_record_version > 0
            and all(
                isinstance(v, UUID)
                for v in (
                    record.request_record_id,
                    record.review_assignment_id,
                    record.expert_account_id,
                    record.expert_actor_id,
                )
            )
            and record.expert_account_id
            in service.return_reader.identity_accounts(
                connection, execution["project_id"], execution["id"]
            )
            and (locked_accounts is None or record.expert_account_id in locked_accounts)
            and record.expert_actor_id not in proposed.author_actor_ids
            and 0 < len(record.source_reference.strip()) <= 256
            and isinstance(record.missing_items, tuple)
            and 0 < len(record.missing_items) <= 20
            and all(isinstance(v, str) and 0 < len(v.strip()) <= 500 for v in record.missing_items)
            and isinstance(record.authority_reason, str)
            and bool(record.authority_reason.strip())
            and len(record.authority_reason) <= 2000
            and record.valid_from.tzinfo is not None
            and record.valid_until.tzinfo is not None
            and record.valid_from <= now < record.valid_until
        )
    except (AttributeError, TypeError):
        valid = False
    if not valid:
        raise AuthError("OBSERVATION_RETURN_INVALID", 409)
    principal = service.authorization._principal(connection, record.expert_account_id)
    if principal.actor_subject_id != record.expert_actor_id:
        raise AuthError("OBSERVATION_RETURN_INVALID", 409)
    project = service.authorization._project(connection, principal, execution["project_id"])
    inputs = service.authorization._lock_inputs(connection, principal, project)
    inputs = (
        inputs[0],
        inputs[1],
        [
            grant
            for grant in inputs[2]
            if grant["kind"] != "assignment" or grant["id"] == record.review_assignment_id
        ],
    )
    facts = ResourceFacts(
        ResourceRef("inspection", execution["id"]),
        project.id,
        proposed.submitted_version,
        frozenset({"review.evidence.request"}),
        "metadata",
        professional_scope=record.professional_scope,
        authors_complete=True,
        collectors=frozenset(proposed.author_actor_ids),
        submitters=frozenset(proposed.author_actor_ids),
    )
    decision = service.authorization._evaluate(
        principal,
        project,
        facts,
        "review.evidence.request",
        inputs,
        connection.execute(text("SELECT clock_timestamp()")).scalar_one(),
    )
    assignment = row(
        connection,
        f"SELECT * FROM {service.ns}.resource_authorizations WHERE project_id=:p AND id=:id FOR SHARE",
        {"p": project.id, "id": record.review_assignment_id},
    )
    if (
        not assignment
        or record.review_assignment_id not in decision.input_record_ids
        or assignment["kind"] != "assignment"
        or assignment["resource_type"] != "inspection"
        or assignment["resource_id"] != execution["id"]
        or assignment["account_id"] != record.expert_account_id
    ):
        raise AuthError("OBSERVATION_RETURN_INVALID", 409)
    return record


def execution_result(execution, *, submitted_version=None):
    result = {
        "project_id": str(execution["project_id"]),
        "execution_id": str(execution["id"]),
        "execution_version": str(execution["version"]),
        "state": execution["state"],
    }
    if submitted_version is not None:
        result["submitted_version"] = str(submitted_version)
    return result


def recheck_consumed_return(service, connection, execution, result, *, locked_accounts=None):
    record = current_return(
        service,
        connection,
        execution,
        original_version=int(result["submitted_version"]),
        locked_accounts=locked_accounts,
    )
    receipt = row(
        connection,
        f"SELECT payload FROM {service.ns}.inspection_supplement_receipts WHERE project_id=:p AND execution_id=:e AND returned_version=:v",
        {"p": execution["project_id"], "e": execution["id"], "v": int(result["execution_version"])},
    )
    if receipt is None or receipt["payload"]["authority_record"] != json_value(asdict(record)):
        raise AuthError("OBSERVATION_RETURN_INVALID", 409)


def append_execution(service, connection, decision, execution, state, reason, *, grants=None):
    version = service.inspections._advance(
        connection,
        "inspection_executions",
        execution["project_id"],
        execution["id"],
        execution["version"],
    )
    fields = {
        k: execution[k]
        for k in (
            "assignee_account_id",
            "assignee_actor_id",
            "assignee_membership_id",
            "assignment_grant_id",
            "access_grant_id",
        )
    }
    service.inspections._insert(
        connection,
        "inspection_execution_versions",
        {
            "project_id": execution["project_id"],
            "execution_id": execution["id"],
            "version": version,
            "state": state,
            **fields,
            **(grants or {}),
            **service.inspections._author(decision, reason),
        },
    )
    return get_execution(connection, service.ns, execution["project_id"], execution["id"])


def apply_return(service, connection, decision, execution, request, *, locked_accounts=None):
    if execution["state"] not in {"submitted", "awaiting_review"}:
        raise AuthError("INSPECTION_STATE_CONFLICT", 409)
    if execution["state"] == "awaiting_review":
        dispatch = row(
            connection,
            f"SELECT submitted_version FROM {service.ns}.review_dispatch_receipts WHERE project_id=:p AND execution_id=:id AND review_execution_version=:v",
            {"p": execution["project_id"], "id": execution["id"], "v": execution["version"]},
        )
        if not dispatch:
            raise AuthError("INSPECTION_STATE_CONFLICT", 409)
        source_version = dispatch["submitted_version"]
        review = execution
    else:
        source_version = execution["version"]
        review = None
    record = current_return(
        service,
        connection,
        execution,
        original_version=source_version,
        locked_accounts=locked_accounts,
    )
    if review is None:
        review = append_execution(
            service, connection, decision, execution, "awaiting_review", request.command.reason
        )
    for grant in sorted((execution["assignment_grant_id"], execution["access_grant_id"]), key=str):
        connection.execute(
            text(
                f"UPDATE {service.ns}.resource_authorizations SET revoked_at=clock_timestamp() WHERE project_id=:p AND id=:id AND revoked_at IS NULL"
            ),
            {"p": execution["project_id"], "id": grant},
        )
    assignee = {
        k: execution[k]
        for k in ("assignee_account_id", "assignee_actor_id", "assignee_membership_id")
    }
    grants = service.inspections._grants(
        connection, decision, execution["id"], assignee, execution["due_at"]
    )
    returned = append_execution(
        service,
        connection,
        decision,
        review,
        "needs_supplement",
        request.command.reason,
        grants=grants,
    )
    payload = {
        "project_id": str(execution["project_id"]),
        "execution_id": str(execution["id"]),
        "submitted_version": str(source_version),
        "request_record_id": str(record.request_record_id),
        "request_record_version": str(record.request_record_version),
        "review_assignment_id": str(record.review_assignment_id),
        "expert_account_id": str(record.expert_account_id),
        "expert_actor_id": str(record.expert_actor_id),
        "source_reference": record.source_reference,
        "missing_items": list(record.missing_items),
        "authority_reason": record.authority_reason,
        "submitted_items": [
            {
                "point_id": str(p),
                "observation_id": str(o),
                "observation_version": str(v),
                "snapshot_id": str(s),
                "manifest_sha256": h,
            }
            for p, o, v, s, h in record.proposal.submitted_items
        ],
        "authority_record": json_value(asdict(record)),
    }
    connection.execute(
        text(
            f"INSERT INTO {service.ns}.inspection_supplement_receipts(id,project_id,execution_id,submitted_version,review_version,returned_version,request_record_id,request_record_version,review_assignment_id,expert_account_id,expert_actor_id,source_reference,valid_from,valid_until,payload) VALUES(:id,:p,:e,:s,:r,:v,:request,:rv,:assignment,:account,:actor,:source,:start,:end,CAST(:payload AS jsonb))"
        ),
        {
            "id": uuid4(),
            "p": execution["project_id"],
            "e": execution["id"],
            "s": source_version,
            "r": review["version"],
            "v": returned["version"],
            "request": record.request_record_id,
            "rv": record.request_record_version,
            "assignment": record.review_assignment_id,
            "account": record.expert_account_id,
            "actor": record.expert_actor_id,
            "source": record.source_reference,
            "start": record.valid_from,
            "end": record.valid_until,
            "payload": json.dumps(payload, ensure_ascii=False),
        },
    )
    if (
        current_return(
            service,
            connection,
            returned,
            original_version=source_version,
            locked_accounts=locked_accounts,
        )
        != record
    ):
        raise AuthError("OBSERVATION_RETURN_INVALID", 409)
    return execution_result(returned, submitted_version=source_version)


def submit_supplement(service, connection, decision, execution, request):
    if execution["state"] != "needs_supplement":
        raise AuthError("INSPECTION_STATE_CONFLICT", 409)
    items = service.supplement_items(connection, execution, request.command.items)
    reuse = {}
    for item in items:
        reuse.update(service.reusable_contexts(connection, execution, item.observation_id))
    service.inspections._submission(connection, decision, execution, items, reuse_contexts=reuse)
    submitted = append_execution(
        service, connection, decision, execution, "submitted", request.command.reason
    )
    for item in items:
        service.inspections._insert(
            connection,
            "inspection_submission_items",
            {
                "project_id": execution["project_id"],
                "execution_id": execution["id"],
                "execution_version": submitted["version"],
                "point_id": item.point_id,
                "observation_id": item.observation_id,
                "observation_version": int(item.observation_version),
                "snapshot_id": item.snapshot_id,
                "manifest_sha256": item.manifest_sha256,
            },
        )
    return execution_result(submitted)
