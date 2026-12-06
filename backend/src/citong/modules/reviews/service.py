from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from citong.modules.authorization.models import ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import get_execution, row
from citong.modules.observations.returns import append_execution, apply_return
from citong.modules.reviews import authority, data
from citong.modules.reviews.adapters import ReviewAdapter, TargetAdapter
from citong.modules.reviews.commands import ACTIONS, Operation
from citong.modules.reviews.operations import Policy
from citong.modules.reviews.readers import ConditionReader, ReturnReader

ASSIGN = {"assign_inspection", "assign_condition", "reassign", "second_opinion"}
PROFESSIONAL = {"accept", "decide", "request_evidence"}
COPY_FIELDS = (
    "submitted_version",
    "inspection_version",
    "dispatch_receipt_id",
    "expert_account_id",
    "expert_actor_id",
    "expert_membership_id",
    "professional_scope",
    "review_assignment_id",
    "review_access_id",
    "consumption_assignment_id",
    "valid_from",
    "valid_until",
    "evidence",
    "evidence_fingerprint",
    "condition_command",
    "excluded_actor_ids",
    "decision_id",
)


class ReviewService:
    def __init__(self, conditions):
        self.conditions = conditions
        self.observations = conditions.observations
        self.inspections = conditions.inspections
        self.authorization = conditions.authorization
        self.auth, self.ns, self.schema = conditions.auth, conditions.ns, conditions.schema
        self.policies = {kind: Policy(self, kind) for kind in ACTIONS}
        for kind, policy in self.policies.items():
            self.authorization.command_policies["review-" + kind] = policy
        self.authorization.adapters["expert_review"] = ReviewAdapter(self)
        for kind in ("review_inspection", "review_component"):
            self.authorization.adapters[kind] = TargetAdapter(self, kind)
        self.observations.return_reader = ReturnReader(self)
        self.conditions.authority_reader = ConditionReader(self)

    def insert(self, connection, table, values, *, json_fields=()):
        return self.conditions.insert(
            connection,
            table,
            values,
            json_fields=tuple(k for k in json_fields if values.get(k) is not None),
        )

    def reference(self, request):
        if request.kind == "assign_inspection":
            return ResourceRef("review_inspection", request.target_id)
        if request.kind == "assign_condition":
            return ResourceRef("review_component", request.command.instruction.body.component_id)
        return ResourceRef("expert_review", request.target_id)

    def actor_allowed(self, decision, item, kind):
        if kind in PROFESSIONAL and decision.principal.account_id != item["expert_account_id"]:
            raise AuthError("AUTH_FORBIDDEN", 403)

    def prepared(self, connection, project, request, decision):
        c, kind = request.command, request.kind
        item = None
        if kind not in {"assign_inspection", "assign_condition"}:
            item = data.current(self, connection, project, request.target_id, lock=True)
            self.actor_allowed(decision, item, kind)
            if item["version"] != int(c.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        if kind == "assign_inspection":
            source, objects, execution = data.inspection_source(
                self, connection, project, request.target_id, int(c.expected_execution_version)
            )
            if execution["state"] != "submitted" or execution["version"] != int(
                c.expected_execution_version
            ):
                raise AuthError("REVIEW_SOURCE_CHANGED", 409)
            if connection.execute(
                text(
                    f"SELECT 1 FROM {self.ns}.expert_reviews r JOIN {self.ns}.expert_review_versions v ON (v.project_id,v.review_id,v.version)=(r.project_id,r.id,r.current_version) WHERE r.project_id=:p AND r.execution_id=:e AND v.submitted_version=:v"
                ),
                {"p": project, "e": execution["id"], "v": execution["version"]},
            ).first():
                raise AuthError("REVIEW_STATE_CONFLICT", 409)
        elif kind == "assign_condition":
            source, objects = data.condition_source(self, connection, project, c.instruction)
        elif kind == "dispute":
            if item["state"] not in {"confirmed", "corrected", "false_positive"}:
                raise AuthError("REVIEW_STATE_CONFLICT", 409)
            return item, item["evidence"], []
        elif kind == "reassign" and item["state"] == "needs_evidence":
            if (
                item["kind"] != "inspection"
                or c.expected_execution_version is None
                or c.instruction is not None
            ):
                raise AuthError("REQUEST_VALIDATION_FAILED", 422)
            source, objects, execution = data.inspection_source(
                self, connection, project, item["execution_id"], int(c.expected_execution_version)
            )
            if (
                execution["state"] != "submitted"
                or execution["version"] != int(c.expected_execution_version)
                or execution["version"] <= item["submitted_version"]
            ):
                raise AuthError("REVIEW_SOURCE_CHANGED", 409)
        else:
            allowed = {
                "accept": {"assigned"},
                "decide": {"in_review"},
                "request_evidence": {"in_review"},
                "reassign": {"assigned", "in_review"},
                "second_opinion": {"disputed"},
            }[kind]
            if item["state"] not in allowed:
                raise AuthError("REVIEW_STATE_CONFLICT", 409)
            if kind == "request_evidence" and item["kind"] != "inspection":
                raise AuthError("REQUEST_VALIDATION_FAILED", 422)
            if kind == "decide" and item["kind"] == "condition" and c.outcome == "corrected":
                raise AuthError("REQUEST_VALIDATION_FAILED", 422)
            if kind == "reassign" and (
                c.instruction is not None or c.expected_execution_version is not None
            ):
                raise AuthError("REQUEST_VALIDATION_FAILED", 422)
            source, objects = data.read_source(self, connection, item)
        if kind == "request_evidence":
            known = {UUID(v[0]) for v in source["return_proposal"]["submitted_items"]}
            if any(m.point_id not in known for m in c.missing_items):
                raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        return item, source, objects

    def execute(self, token, project, command, key, *, target=None, request_id=None):
        request = Operation.build(command, key, target)
        policy = self.policies[request.kind]
        ref = self.reference(request)
        request_id = request_id or uuid4()
        try:
            with self.authorization.command(
                token, project, "review-" + request.kind, ref, request, request_id=request_id
            ) as (connection, auth):
                if auth.lookup.state == "new":
                    _, source, objects = self.prepared(
                        connection, project, request, auth.decisions[0]
                    )
                    verified = source["fingerprint"]
                else:
                    old = policy.operation(connection, auth.lookup)
                    if old["request_fingerprint"] != request.fingerprint:
                        raise AuthError("REVIEW_IDEMPOTENCY_CONFLICT", 409)
                    objects = []
                    verified = None
                auth.recheck()
            self.observations.verify_objects(objects)
            with self.authorization.command(
                token, project, "review-" + request.kind, ref, request, request_id=request_id
            ) as (connection, auth):
                decision = auth.decisions[0]
                policy.ready(connection)
                if auth.lookup.state != "new":
                    old = policy.operation(connection, auth.lookup)
                    if old["request_fingerprint"] != request.fingerprint:
                        raise AuthError("REVIEW_IDEMPOTENCY_CONFLICT", 409)
                    self.insert(
                        connection,
                        "expert_review_replays",
                        {
                            "id": uuid4(),
                            "project_id": project,
                            "operation_id": old["id"],
                            "request_id": request_id,
                            "account_id": decision.principal.account_id,
                            "actor_subject_id": decision.principal.actor_subject_id,
                        },
                    )
                    auth.recheck()
                    return old["result"]
                before, source, _ = self.prepared(connection, project, request, decision)
                if source["fingerprint"] != verified:
                    raise AuthError("REVIEW_SOURCE_CHANGED", 409)
                operation = uuid4()
                result = self.apply(
                    connection, decision, request, before, source, operation, auth.locked_accounts
                )
                response = {"operation_id": str(operation), "state": "succeeded", "result": result}
                self.insert(
                    connection,
                    "expert_review_operations",
                    {
                        "id": operation,
                        "project_id": project,
                        "account_id": decision.principal.account_id,
                        "actor_subject_id": decision.principal.actor_subject_id,
                        "key_digest": policy.digest(auth.lookup.scope, request),
                        "request_fingerprint": request.fingerprint,
                        "command_kind": request.kind,
                        "target_id": ref.id if request.kind == "assign_condition" else target,
                        "review_id": UUID(result["review_id"]),
                        "review_version": int(result["version"]),
                        "request_id": request_id,
                        "reason": command.reason,
                        "result": response,
                    },
                    json_fields=("result",),
                )
                auth.recheck()
                final = data.current(self, connection, project, UUID(result["review_id"]))
                if request.kind in ASSIGN | PROFESSIONAL:
                    authority.eligibility(
                        self,
                        connection,
                        project,
                        final["expert_account_id"],
                        final["professional_scope"],
                        final["excluded_actor_ids"],
                        final["review_id"],
                        assignment_grant_id=final["review_assignment_id"],
                        locked_accounts=auth.locked_accounts,
                    )
                    self.current_consumption_grant(connection, final)
                auth.recheck()
                return response
        except (IntegrityError, OperationalError) as exc:
            if getattr(exc.orig, "sqlstate", None) in {
                "23505",
                "23503",
                "23514",
                "40001",
                "40P01",
                "55P03",
            }:
                raise AuthError("REVIEW_STATE_CONFLICT", 409) from None
            raise

    def current_consumption_grant(self, connection, item):
        grant = row(
            connection,
            f"SELECT * FROM {self.ns}.resource_authorizations WHERE project_id=:p AND id=:id FOR SHARE",
            {"p": item["project_id"], "id": item["consumption_assignment_id"]},
        )
        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        if (
            not grant
            or not self.authorization._valid(grant, now)
            or not item["valid_from"] <= now < item["valid_until"]
        ):
            raise AuthError("REVIEW_ASSIGNMENT_CHANGED", 409)

    def append(self, connection, decision, identity, version, values, operation, reason):
        if version > 1:
            changed = connection.execute(
                text(
                    f"UPDATE {self.ns}.expert_reviews SET current_version=:v WHERE project_id=:p AND id=:id AND current_version=:old RETURNING id"
                ),
                {"v": version, "old": version - 1, "p": decision.project.id, "id": identity},
            ).first()
            if not changed:
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        self.insert(
            connection,
            "expert_review_versions",
            {
                "project_id": decision.project.id,
                "review_id": identity,
                "version": version,
                **values,
                "operation_id": operation,
                "changed_by_account_id": decision.principal.account_id,
                "changed_by_actor_id": decision.principal.actor_subject_id,
                "changed_by_membership_id": decision.project.membership_id,
                "changed_by_authorization_version": decision.project.authorization_version,
                "changed_by_authorization_status": "active",
                "reason": reason,
            },
            json_fields=("evidence", "condition_command"),
        )

    def apply(self, connection, decision, request, before, source, operation, locked_accounts):
        c, kind, project = request.command, request.kind, decision.project.id
        new = kind in {"assign_inspection", "assign_condition", "second_opinion"}
        identity = uuid4() if new else before["review_id"]
        version = 1 if new else before["version"] + 1
        review_kind = (
            ("inspection" if kind == "assign_inspection" else "condition")
            if before is None
            else before["kind"]
        )
        execution_id = (
            (request.target_id if review_kind == "inspection" else None)
            if before is None
            else before["execution_id"]
        )
        component_id = (
            (UUID(source["component_id"]) if review_kind == "condition" else None)
            if before is None
            else before["component_id"]
        )
        if new:
            self.insert(
                connection,
                "expert_reviews",
                {
                    "id": identity,
                    "project_id": project,
                    "kind": review_kind,
                    "execution_id": execution_id,
                    "component_id": component_id,
                    "predecessor_review_id": before["review_id"] if before else None,
                    "predecessor_version": before["version"] if before else None,
                    "predecessor_decision_id": before["decision_id"] if before else None,
                },
            )
        values = (
            {key: before[key] for key in COPY_FIELDS}
            if before
            else {
                "submitted_version": None,
                "inspection_version": None,
                "dispatch_receipt_id": None,
                "decision_id": None,
                "condition_command": None,
            }
        )
        if kind in ASSIGN:
            excluded = {UUID(v) for v in source["author_actor_ids"]}
            if before:
                excluded.update(UUID(str(v)) for v in before["excluded_actor_ids"])
                new_principal = self.authorization._principal(connection, c.expert_account_id)
                if new_principal.actor_subject_id == before["expert_actor_id"] and not (
                    kind == "reassign" and before["state"] == "needs_evidence"
                ):
                    raise AuthError("AUTH_FORBIDDEN", 403)
                if kind == "second_opinion":
                    excluded.add(before["expert_actor_id"])
                authority.revoke(self, connection, project, before)
            grants = authority.dispatch(
                self,
                connection,
                decision,
                identity,
                review_kind,
                execution_id or component_id,
                c,
                excluded,
                locked_accounts=locked_accounts,
            )
            values.update(
                grants,
                state="assigned",
                evidence=source,
                evidence_fingerprint=source["fingerprint"],
                excluded_actor_ids=sorted(excluded, key=str),
                decision_id=None,
            )
            if review_kind == "condition":
                values["condition_command"] = (
                    c.instruction.model_dump(mode="json")
                    if before is None
                    else before["condition_command"]
                )
            elif before is None or (kind == "reassign" and before["state"] == "needs_evidence"):
                execution = get_execution(connection, self.ns, project, execution_id, lock=True)
                routed = append_execution(
                    self.observations, connection, decision, execution, "awaiting_review", c.reason
                )
                dispatch = uuid4()
                values.update(
                    submitted_version=execution["version"],
                    inspection_version=routed["version"],
                    dispatch_receipt_id=dispatch,
                )
                self.insert(
                    connection,
                    "review_dispatch_receipts",
                    {
                        "id": dispatch,
                        "project_id": project,
                        "review_id": identity,
                        "execution_id": execution_id,
                        "review_version": version,
                        "submitted_version": execution["version"],
                        "review_execution_version": routed["version"],
                        "operation_id": operation,
                    },
                )
            self.append(connection, decision, identity, version, values, operation, c.reason)
        else:
            if kind != "dispute":
                self.current_consumption_grant(connection, before)
            values["state"] = {
                "accept": "in_review",
                "dispute": "disputed",
                "decide": getattr(c, "outcome", None),
                "request_evidence": "needs_evidence",
            }[kind]
            if kind in {"decide", "request_evidence"}:
                identity_decision = uuid4()
                values["decision_id"] = identity_decision
                self.insert(
                    connection,
                    "expert_review_decisions",
                    {
                        "id": identity_decision,
                        "project_id": project,
                        "review_id": identity,
                        "review_version": version,
                        "operation_id": operation,
                        "outcome": values["state"],
                        "opinion": c.opinion,
                        "reason": c.reason,
                        "missing_items": [v.model_dump(mode="json") for v in c.missing_items]
                        if kind == "request_evidence"
                        else [],
                        "expert_account_id": decision.principal.account_id,
                        "expert_actor_id": decision.principal.actor_subject_id,
                        "professional_scope": before["professional_scope"],
                        "review_assignment_id": before["review_assignment_id"],
                        "consumption_assignment_id": before["consumption_assignment_id"],
                        "authorization_input_ids": list(
                            dict.fromkeys(
                                (*decision.input_record_ids, before["consumption_assignment_id"])
                            )
                        ),
                        "evidence_fingerprint": source["fingerprint"],
                        "valid_from": connection.execute(
                            text("SELECT clock_timestamp()")
                        ).scalar_one(),
                        "valid_until": before["valid_until"],
                    },
                    json_fields=("missing_items",),
                )
            self.append(connection, decision, identity, version, values, operation, c.reason)
            if kind == "decide" and c.coverage_statements:
                from citong.modules.notifications.statistics import record_coverage

                record_coverage(
                    self, connection, project, identity_decision, source, c.coverage_statements
                )
            if kind == "decide" and c.risk_opinions:
                from citong.modules.reviews.conclusions import record_opinions

                record_opinions(
                    self, connection, project, identity_decision, source, c.risk_opinions
                )
            if kind == "request_evidence":
                execution = get_execution(connection, self.ns, project, execution_id, lock=True)
                apply_return(
                    self.observations,
                    connection,
                    decision,
                    execution,
                    request,
                    locked_accounts=locked_accounts,
                )
            elif kind == "dispute":
                pass
        execution = (
            get_execution(connection, self.ns, project, execution_id) if execution_id else None
        )
        return {
            "project_id": str(project),
            "review_id": str(identity),
            "version": str(version),
            "state": values["state"],
            "decision_id": str(values["decision_id"]) if values["decision_id"] else None,
            "execution_id": str(execution_id) if execution_id else None,
            "execution_version": str(execution["version"]) if execution else None,
            "relationship_applied": False,
        }
