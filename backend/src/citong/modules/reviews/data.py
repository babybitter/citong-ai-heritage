import hashlib
from dataclasses import asdict
from uuid import UUID

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.conditions import data as condition_data
from citong.modules.conditions.commands import Operation as ConditionOperation
from citong.modules.evidence.repository import read_snapshot
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import get_execution, row
from citong.modules.observations.returns import proposal as return_proposal


def available(service, connection):
    if (
        connection.execute(
            text("SELECT to_regclass(:name)"), {"name": service.ns + ".expert_reviews"}
        ).scalar_one()
        is None
    ):
        raise AuthError("REVIEW_UNAVAILABLE", 503)


def current(service, connection, project, identity, *, version=None, lock=False):
    available(service, connection)
    head = row(
        connection,
        f"SELECT * FROM {service.ns}.expert_reviews WHERE project_id=:p AND id=:id"
        + (" FOR UPDATE" if lock else ""),
        {"p": project, "id": identity},
    )
    if head is None:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    revision = row(
        connection,
        f"SELECT * FROM {service.ns}.expert_review_versions WHERE project_id=:p AND review_id=:id AND version=:v",
        {"p": project, "id": identity, "v": version or head["current_version"]},
    )
    if revision is None:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    return {**head, **revision}


def inspection_source(service, connection, project, identity, submitted_version):
    execution = get_execution(connection, service.ns, project, identity, lock=True)
    original = get_execution(connection, service.ns, project, identity, version=submitted_version)
    if original["state"] != "submitted":
        raise AuthError("REVIEW_SOURCE_CHANGED", 409)
    proposal = return_proposal(service.observations, connection, execution, submitted_version)
    authors = set(proposal.author_actor_ids)
    observations, objects = [], []
    for point, observation, version, snapshot, _ in proposal.submitted_items:
        observed, files = condition_data.evidence(
            service.conditions,
            connection,
            project,
            {"observation_id": observation, "observation_version": version},
        )
        for field in ("execution_version", "execution_state"):
            observed.pop(field)
        historical = condition_data.chain(
            service.conditions, connection, project, point, observed["point_version"]
        )
        present = condition_data.chain(
            service.conditions, connection, project, point, available=True
        )
        if [a.asset_id for a in historical] != [a.asset_id for a in present]:
            raise AuthError("REVIEW_SOURCE_CHANGED", 409)
        observed["current_chain"] = [
            {"asset_id": a.asset_id, "version": a.version} for a in present
        ]
        observations.append(observed)
        objects.extend(files)
        exact = read_snapshot(
            connection, schema=service.schema, project_id=project, snapshot_id=snapshot
        )
        annotation_accounts = [
            UUID(a["annotation"]["author_account_id"]) for a in exact["annotations"]
        ]
        if annotation_accounts:
            authors.update(
                connection.execute(
                    text(f"SELECT actor_subject_id FROM {service.ns}.accounts WHERE id=ANY(:ids)"),
                    {"ids": annotation_accounts},
                ).scalars()
            )
    authors.update(
        connection.execute(
            text(
                f"SELECT DISTINCT a.actor_subject_id FROM {service.ns}.inspection_execution_versions v JOIN {service.ns}.accounts a ON a.id=v.changed_by_account_id WHERE v.project_id=:p AND v.execution_id=:id AND v.version<=:v AND v.state IN ('draft','submitted')"
            ),
            {"p": project, "id": identity, "v": submitted_version},
        ).scalars()
    )
    value = condition_data.public(
        {
            "kind": "inspection",
            "project_id": project,
            "execution_id": identity,
            "submitted_version": submitted_version,
            "return_proposal": asdict(proposal),
            "observations": observations,
            "objects": objects,
            "author_actor_ids": sorted(authors, key=str),
            "evidence_ready": bool(objects),
        }
    )
    value["fingerprint"] = hashlib.sha256(canonical(value)).hexdigest()
    return value, objects, execution


def condition_source(service, connection, project, instruction):
    request = ConditionOperation.build(
        instruction.body, "T055-source-command", getattr(instruction, "target_id", None)
    )
    value, objects = condition_data.proposal(service.conditions, connection, project, request)
    return value, objects


def read_source(service, connection, item):
    if item["kind"] == "inspection":
        value, objects, execution = inspection_source(
            service, connection, item["project_id"], item["execution_id"], item["submitted_version"]
        )
        if (
            execution["state"] != "awaiting_review"
            or execution["version"] != item["inspection_version"]
        ):
            raise AuthError("REVIEW_SOURCE_CHANGED", 409)
    else:
        from pydantic import TypeAdapter

        from citong.modules.reviews.commands import Instruction

        value, objects = condition_source(
            service,
            connection,
            item["project_id"],
            TypeAdapter(Instruction).validate_python(item["condition_command"]),
        )
    if value["fingerprint"] != item["evidence_fingerprint"]:
        raise AuthError("REVIEW_SOURCE_CHANGED", 409)
    return value, objects


def public(value):
    return condition_data.public(value)
