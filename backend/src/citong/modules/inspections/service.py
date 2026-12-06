import base64
import hashlib
import hmac
import json
from dataclasses import asdict
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.audit.models import (
    AuthorizationReferences,
    BusinessEvent,
    ChangeSummary,
    SnapshotReference,
)
from citong.modules.audit.repository import append_business_event
from citong.modules.authorization.models import ResourceRef
from citong.modules.authorization.policy import get_rule, role_allowed
from citong.modules.evidence.repository import read_snapshot
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.commands import ACTIONS, InspectionOperation
from citong.modules.inspections.contexts import (
    InspectionAdapter,
    InspectionCaptureReader,
    InspectionProposal,
    clearance,
    current_points,
)
from citong.modules.inspections.operations import InspectionCommandPolicy
from citong.modules.inspections.repository import get_execution, get_plan, json_value, public, row


class InspectionService:
    def __init__(self, authorization, *, authority_reader=None):
        self.authorization = authorization
        self.auth = authorization.auth
        self.ns = authorization.ns
        self.schema = self.auth.settings.auth_schema
        self.authority_reader = authority_reader
        self.policies = {kind: InspectionCommandPolicy(self, kind) for kind in ACTIONS}
        for kind, policy in self.policies.items():
            authorization.command_policies["inspection-" + kind] = policy
        for kind in ("inspection_collection", "inspection_plan", "inspection"):
            authorization.adapters[kind] = InspectionAdapter(self, kind)
        self.capture_reader = InspectionCaptureReader(self)

    def install_uploads(self, application, *, keys, object_store):
        from citong.modules.storage.service import UploadService

        service = UploadService(
            self.authorization,
            schema=self.schema,
            keys=keys,
            context_reader=self.capture_reader,
            object_store=object_store,
        )
        application.state.storage_uploads = service
        self.object_store = object_store
        return service

    def valid_deadline(self, connection, item):
        if item["due_at"] <= connection.execute(text("SELECT clock_timestamp()")).scalar_one():
            raise AuthError("INSPECTION_DEADLINE_EXPIRED", 409)

    def assignee(self, connection, project, account):
        principal = self.authorization._principal(connection, account)
        context = self.authorization._project(connection, principal, project)
        if principal.subject_kind != "person" or not role_allowed(
            get_rule("capture.execute"), context
        ):
            raise AuthError("INSPECTION_ASSIGNEE_INVALID", 422)
        return {
            "assignee_account_id": account,
            "assignee_actor_id": principal.actor_subject_id,
            "assignee_membership_id": context.membership_id,
        }

    def exact_assignee(self, connection, decision, identity, *, assignment_action=None):
        item = get_execution(connection, self.ns, decision.project.id, identity, lock=True)
        if (
            item["assignee_account_id"],
            item["assignee_actor_id"],
            item["assignee_membership_id"],
        ) != (
            decision.principal.account_id,
            decision.principal.actor_subject_id,
            decision.project.membership_id,
        ):
            raise AuthError("AUTH_FORBIDDEN", 403)
        grant = row(
            connection,
            f"SELECT * FROM {self.ns}.resource_authorizations WHERE project_id=:p AND id=:id FOR SHARE",
            {"p": decision.project.id, "id": item["assignment_grant_id"]},
        )
        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        if (
            not grant
            or not self.authorization._valid(grant, now)
            or (assignment_action or decision.action) not in grant["allowed_actions"]
        ):
            raise AuthError("AUTH_FORBIDDEN", 403)
        return item

    def submit_visibility(self, connection, decision, identity):
        item = self.exact_assignee(connection, decision, identity)
        if item["state"] != "submitted":
            raise AuthError("INSPECTION_STATE_CONFLICT", 409)
        current_points(connection, self, decision.project.id, item["points"], active=True)
        clearance(connection, self, self.proposal(item))
        self.valid_deadline(connection, item)
        return item

    @staticmethod
    def proposal(item):
        return InspectionProposal(
            item["project_id"],
            item["plan_id"],
            item["plan_version"],
            item["id"],
            item["version"],
            item["assignee_account_id"],
            item["assignee_actor_id"],
            tuple((p["asset_id"], p["asset_version"]) for p in item["points"]),
        )

    def _author(self, decision, reason):
        return {
            "changed_by_account_id": decision.principal.account_id,
            "changed_by_membership_id": decision.project.membership_id,
            "changed_by_authorization_version": decision.project.authorization_version,
            "reason": reason,
        }

    def _insert(self, connection, table, values):
        connection.execute(
            text(
                f"INSERT INTO {self.ns}.{table} ({','.join(values)}) VALUES ({','.join(':' + k for k in values)})"
            ),
            values,
        )

    def _advance(self, connection, table, project, identity, expected):
        value = connection.execute(
            text(
                f"UPDATE {self.ns}.{table} SET current_version=current_version+1 WHERE project_id=:p AND id=:id AND current_version=:v AND current_version<9223372036854775807 RETURNING current_version"
            ),
            {"p": project, "id": identity, "v": expected},
        ).scalar_one_or_none()
        if value is None:
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        return value

    def _grants(self, connection, decision, identity, assignee, due_at):
        now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
        values = []
        for kind, actions in [
            ("assignment", ["capture.execute", "observation.submit", "observation.supplement"]),
            ("access_scope", ["task.read"]),
        ]:
            grant = uuid4()
            values.append(grant)
            self._insert(
                connection,
                "resource_authorizations",
                {
                    "id": grant,
                    "project_id": decision.project.id,
                    "kind": kind,
                    "membership_id": assignee["assignee_membership_id"],
                    "account_id": assignee["assignee_account_id"],
                    "resource_type": "inspection",
                    "resource_id": identity,
                    "verification_status": "verified",
                    "allowed_actions": actions,
                    "data_classes": ["metadata"],
                    "allowed_purposes": [],
                    "proof_reference": f"inspection:{identity}; manager assignment",
                    "verified_by_account_id": decision.principal.account_id,
                    "valid_from": now,
                    "valid_until": due_at,
                },
            )
        return {"assignment_grant_id": values[0], "access_grant_id": values[1]}

    def _plan(self, connection, decision, request):
        command = request.command
        project = decision.project.id
        before = (
            get_plan(connection, self.ns, project, request.target_id, lock=True)
            if request.kind == "revise"
            else None
        )
        if before:
            if before["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if connection.execute(
                text(
                    f"SELECT 1 FROM {self.ns}.inspection_executions WHERE project_id=:p AND plan_id=:id"
                ),
                {"p": project, "id": request.target_id},
            ).first():
                raise AuthError("INSPECTION_PLAN_FROZEN", 409)
        elif connection.execute(
            text(f"SELECT 1 FROM {self.ns}.inspection_plans WHERE project_id=:p AND code=:code"),
            {"p": project, "code": command.code},
        ).first():
            raise AuthError("INSPECTION_CODE_CONFLICT", 409)
        self.valid_deadline(connection, {"due_at": command.due_at})
        assignee = self.assignee(connection, project, command.assignee_account_id)
        points = [
            {"asset_id": p.asset_id, "asset_version": int(p.asset_version)} for p in command.points
        ]
        current_points(connection, self, project, points, active=False)
        identity = request.target_id or uuid4()
        if before:
            version = self._advance(
                connection, "inspection_plans", project, identity, before["version"]
            )
        else:
            version = 1
            self._insert(
                connection,
                "inspection_plans",
                {
                    "id": identity,
                    "project_id": project,
                    "code": command.code,
                    "responsible_account_id": decision.principal.account_id,
                    "responsible_actor_id": decision.principal.actor_subject_id,
                },
            )
        self._insert(
            connection,
            "inspection_plan_versions",
            {
                "project_id": project,
                "plan_id": identity,
                "version": version,
                "name": command.name,
                "scope_description": command.scope_description,
                "due_at": command.due_at,
                **assignee,
                **self._author(decision, command.reason),
            },
        )
        for position, point in enumerate(points, 1):
            self._insert(
                connection,
                "inspection_plan_points",
                {
                    "project_id": project,
                    "plan_id": identity,
                    "plan_version": version,
                    "position": position,
                    **point,
                },
            )
        return (
            before,
            get_plan(connection, self.ns, project, identity),
            None,
            "created" if before is None else "updated",
        )

    def _start(self, connection, decision, request):
        project = decision.project.id
        plan = get_plan(connection, self.ns, project, request.target_id, lock=True)
        if plan["version"] != int(request.command.expected_version):
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        previous = connection.execute(
            text(
                f"SELECT id FROM {self.ns}.inspection_executions WHERE project_id=:p AND plan_id=:id"
            ),
            {"p": project, "id": plan["id"]},
        ).scalar_one_or_none()
        if previous:
            return (
                None,
                get_execution(connection, self.ns, project, previous),
                None,
                "already_started",
            )
        self.valid_deadline(connection, plan)
        assignee = self.assignee(connection, project, plan["assignee_account_id"])
        if assignee["assignee_actor_id"] != plan["assignee_actor_id"]:
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        current_points(connection, self, project, plan["points"], active=True)
        identity = uuid4()
        item = {
            "id": identity,
            "project_id": project,
            "plan_id": plan["id"],
            "plan_version": plan["version"],
            "version": 1,
            **assignee,
            "points": plan["points"],
            "due_at": plan["due_at"],
        }
        confirmed = clearance(connection, self, self.proposal(item))
        self._insert(
            connection,
            "inspection_executions",
            {
                "id": identity,
                "project_id": project,
                "plan_id": plan["id"],
                "plan_version": plan["version"],
            },
        )
        self._insert(
            connection,
            "inspection_execution_versions",
            {
                "project_id": project,
                "execution_id": identity,
                "version": 1,
                "state": "draft",
                **assignee,
                **self._grants(connection, decision, identity, assignee, plan["due_at"]),
                **self._author(decision, request.command.reason),
            },
        )
        return None, get_execution(connection, self.ns, project, identity), confirmed, "created"

    def _submission(self, connection, decision, execution, items, *, reuse_contexts=None):
        reuse_contexts = reuse_contexts or {}
        points = {p["asset_id"]: p["asset_version"] for p in execution["points"]}
        if {i.point_id for i in items} != set(points):
            raise AuthError("INSPECTION_EVIDENCE_INCOMPLETE", 409)
        for item in items:
            observation = row(
                connection,
                f"SELECT v.* FROM {self.ns}.observation_versions v JOIN {self.ns}.observations h ON (h.project_id,h.id,h.current_version)=(v.project_id,v.observation_id,v.version) WHERE v.project_id=:p AND v.observation_id=:id AND v.version=:v FOR SHARE OF h",
                {
                    "p": decision.project.id,
                    "id": item.observation_id,
                    "v": int(item.observation_version),
                },
            )
            if not observation or (
                observation["asset_id"],
                observation["asset_version"],
                observation["evidence_snapshot_id"],
                observation["evidence_state"],
                observation["author_account_id"],
            ) != (
                item.point_id,
                points[item.point_id],
                item.snapshot_id,
                "bound",
                decision.principal.account_id,
            ):
                raise AuthError("INSPECTION_EVIDENCE_INCOMPLETE", 409)
            snapshot = read_snapshot(
                connection,
                schema=self.schema,
                project_id=decision.project.id,
                snapshot_id=item.snapshot_id,
            )
            if (
                not snapshot
                or snapshot["manifest_sha256"] != item.manifest_sha256
                or hashlib.sha256(snapshot["manifest_text"].encode()).hexdigest()
                != item.manifest_sha256
            ):
                raise AuthError("INSPECTION_EVIDENCE_INCOMPLETE", 409)
            files = (
                connection.execute(
                    text(
                        f"SELECT f.role,c.id AS capture_id,c.asset_id,c.asset_version,c.original_file_id,c.privacy_state,c.allowed_uses,c.retain_until,o.integrity_fault_code,o.state AS object_state,u.state AS upload_state,u.context_kind,u.context_id,u.context_version,u.account_id,u.actor_subject_id FROM {self.ns}.evidence_snapshot_files f JOIN {self.ns}.evidence_captures c ON (c.project_id,c.id)=(f.project_id,f.capture_id) LEFT JOIN {self.ns}.storage_objects o ON o.project_id=c.project_id AND o.file_id=c.original_file_id AND o.representation='original' LEFT JOIN {self.ns}.upload_intents u ON (u.project_id,u.id)=(o.project_id,o.upload_id) WHERE f.project_id=:p AND f.snapshot_id=:id ORDER BY f.file_id FOR SHARE OF c"
                    ),
                    {"p": decision.project.id, "id": item.snapshot_id},
                )
                .mappings()
                .all()
            )
            if not {"overall", "context", "detail"}.issubset({f["role"] for f in files}) or any(
                (
                    f["asset_id"],
                    f["asset_version"],
                    f["object_state"],
                    f["upload_state"],
                    f["context_kind"],
                    f["context_id"],
                    f["context_version"],
                    f["account_id"],
                    f["actor_subject_id"],
                )
                != (
                    item.point_id,
                    points[item.point_id],
                    "registered",
                    "confirmed",
                    "inspection",
                    execution["id"],
                    reuse_contexts.get(
                        (f["original_file_id"], f["capture_id"]), execution["version"]
                    ),
                    decision.principal.account_id,
                    decision.principal.actor_subject_id,
                )
                for f in files
            ):
                raise AuthError("INSPECTION_EVIDENCE_INCOMPLETE", 409)
            now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
            if any(
                f["integrity_fault_code"]
                or f["privacy_state"] not in {"reviewed_clear", "redacted"}
                or not {"capture", "store", "review"}.issubset(f["allowed_uses"])
                or f["retain_until"] is None
                or f["retain_until"] <= now
                for f in files
            ):
                raise AuthError("INSPECTION_EVIDENCE_INCOMPLETE", 409)

    def _transition(self, connection, decision, request):
        project = decision.project.id
        before = get_execution(connection, self.ns, project, request.target_id, lock=True)
        if request.kind == "submit":
            before = self.exact_assignee(connection, decision, request.target_id)
        if before["version"] != int(request.command.expected_version):
            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
        if before["state"] == "cancelled" or (
            request.kind in {"assign", "submit"} and before["state"] != "draft"
        ):
            raise AuthError("INSPECTION_STATE_CONFLICT", 409)
        confirmed = None
        fields = {
            k: before[k]
            for k in (
                "assignee_account_id",
                "assignee_actor_id",
                "assignee_membership_id",
                "assignment_grant_id",
                "access_grant_id",
            )
        }
        state = (
            "cancelled"
            if request.kind == "cancel"
            else "submitted"
            if request.kind == "submit"
            else "draft"
        )
        if request.kind != "cancel":
            self.valid_deadline(connection, before)
        if request.kind == "assign":
            target = self.assignee(connection, project, request.command.assignee_account_id)
            if target["assignee_account_id"] == before["assignee_account_id"]:
                raise AuthError("INSPECTION_STATE_CONFLICT", 409)
            for grant in sorted(
                (before["assignment_grant_id"], before["access_grant_id"]), key=str
            ):
                connection.execute(
                    text(
                        f"UPDATE {self.ns}.resource_authorizations SET revoked_at=clock_timestamp() WHERE project_id=:p AND id=:id AND revoked_at IS NULL"
                    ),
                    {"p": project, "id": grant},
                )
            fields = {
                **target,
                **self._grants(connection, decision, before["id"], target, before["due_at"]),
            }
        if request.kind == "submit":
            current_points(connection, self, project, before["points"], active=True)
            confirmed = clearance(connection, self, self.proposal(before))
            self._submission(connection, decision, before, request.command.items)
        version = self._advance(
            connection, "inspection_executions", project, before["id"], before["version"]
        )
        self._insert(
            connection,
            "inspection_execution_versions",
            {
                "project_id": project,
                "execution_id": before["id"],
                "version": version,
                "state": state,
                **fields,
                **self._author(decision, request.command.reason),
            },
        )
        if request.kind == "submit":
            for item in request.command.items:
                self._insert(
                    connection,
                    "inspection_submission_items",
                    {
                        "project_id": project,
                        "execution_id": before["id"],
                        "execution_version": version,
                        "point_id": item.point_id,
                        "observation_id": item.observation_id,
                        "observation_version": int(item.observation_version),
                        "snapshot_id": item.snapshot_id,
                        "manifest_sha256": item.manifest_sha256,
                    },
                )
        return (
            before,
            get_execution(connection, self.ns, project, before["id"]),
            confirmed,
            "updated",
        )

    def _event(
        self,
        connection,
        decision,
        request,
        scope,
        operation,
        request_id,
        after,
        *,
        before=None,
        causation=None,
    ):
        kinds = {
            "create": "inspection.plan.created",
            "revise": "inspection.plan.revised",
            "start": "inspection.started",
            "assign": "inspection.assigned",
            "cancel": "inspection.cancelled",
            "submit": "inspection.submitted",
        }
        snapshots = (
            tuple(
                SnapshotReference(snapshot_id=i.snapshot_id, manifest_sha256=i.manifest_sha256)
                for i in request.command.items
            )
            if request.kind == "submit"
            else ()
        )
        return append_business_event(
            connection,
            BusinessEvent(
                event_type="idempotency.replayed" if causation else kinds[request.kind],
                request_id=request_id,
                correlation_id=request_id,
                project_id=decision.project.id,
                actor_subject_id=decision.principal.actor_subject_id,
                actor_account_id=decision.principal.account_id,
                actor_kind="person",
                action=ACTIONS[request.kind],
                object_kind="inspection_plan"
                if request.kind in {"create", "revise"}
                else "inspection",
                object_id=after["id"],
                before_version=str(before["version"]) if before else None,
                after_version=str(after["version"]),
                expected_version=getattr(request.command, "expected_version", None),
                operation_id=operation,
                causation_event_id=causation,
                outcome="replayed" if causation else "committed",
                reason_code="REPLAYED" if causation else "ALLOWED",
                change_summary=ChangeSummary(
                    changed_fields=() if causation else ("state", "version"),
                    from_state=before.get("state", "draft") if before else None,
                    to_state=after.get("state", "draft"),
                    evidence_count=len(snapshots),
                ),
                evidence_snapshot_refs=snapshots,
                authorization_context_refs=AuthorizationReferences(
                    membership_id=decision.project.membership_id,
                    authorization_version=str(decision.project.authorization_version),
                    policy_version="T005-v1",
                    input_record_ids=decision.input_record_ids,
                ),
                idempotency_key_digest=self.policies[request.kind].digest(scope, request),
                idempotency_key_id="auth-rate-derived-v1",
                request_fingerprint=request.fingerprint,
                fingerprint_version="T047-v1",
            ),
            schema=self.schema,
        )

    def execute(self, token, project, command, key, *, target_id=None, request_id=None):
        request = InspectionOperation.build(command, key, target_id)
        request_id = request_id or uuid4()
        if request.kind == "submit" and getattr(self, "verify_submission", None) is not None:
            self.verify_submission(token, project, command, key, target_id, request_id)
        policy = self.policies[request.kind]
        kind = (
            "inspection_collection"
            if request.kind == "create"
            else "inspection_plan"
            if request.kind in {"revise", "start"}
            else "inspection"
        )
        target = ResourceRef(kind, target_id or project)
        with self.authorization.command(
            token, project, "inspection-" + request.kind, target, request, request_id=request_id
        ) as (connection, authorized):
            decision = authorized.decisions[0]
            policy.ready(connection)
            authorized.recheck()
            if request.kind == "submit":
                self.exact_assignee(connection, decision, target_id)
            if authorized.lookup.state != "new":
                previous = policy.operation(connection, authorized.lookup)
                if previous["request_fingerprint"] != request.fingerprint:
                    raise AuthError("INSPECTION_IDEMPOTENCY_CONFLICT", 409)
                if previous["state"] != "succeeded":
                    raise AuthError("INSPECTION_CONFIGURATION_UNAVAILABLE", 503)
                response = previous["result"]
                if request.kind == "submit":
                    visible = self.submit_visibility(connection, decision, target_id)
                    self._submission(
                        connection,
                        decision,
                        {**visible, "version": int(response["result"]["version"]) - 1},
                        request.command.items,
                    )
                old = response["result"]
                old = {**old, "id": UUID(old["id"])}
                self._event(
                    connection,
                    decision,
                    request,
                    authorized.lookup.scope,
                    previous["id"],
                    request_id,
                    old,
                    causation=previous["committed_event_id"],
                )
                authorized.recheck()
                return response
            operation = policy.begin(connection, authorized, request)
            handler = (
                self._plan
                if request.kind in {"create", "revise"}
                else self._start
                if request.kind == "start"
                else self._transition
            )
            before, after, confirmed, outcome = handler(connection, decision, request)
            response = {
                "operation_id": str(operation),
                "state": "succeeded",
                "outcome": outcome,
                "result": public(after),
            }
            if confirmed:
                values = {
                    "id": uuid4(),
                    "project": project,
                    "execution": after["id"],
                    "version": after["version"],
                    "source": confirmed.source_reference,
                    "expert": confirmed.expert_actor_id,
                    "manager": confirmed.manager_actor_id,
                    "sha": confirmed.proposal.digest(),
                    "snapshot": json.dumps(json_value(asdict(confirmed)), ensure_ascii=False),
                    "from": confirmed.valid_from,
                    "until": confirmed.valid_until,
                }
                connection.execute(
                    text(
                        f"INSERT INTO {self.ns}.inspection_authority_receipts(id,project_id,execution_id,execution_version,source_reference,expert_actor_id,manager_actor_id,proposal_sha256,snapshot,valid_from,valid_until) VALUES(:id,:project,:execution,:version,:source,:expert,:manager,:sha,CAST(:snapshot AS jsonb),:from,:until)"
                    ),
                    values,
                )
            event = self._event(
                connection,
                decision,
                request,
                authorized.lookup.scope,
                operation,
                request_id,
                after,
                before=before,
            )
            policy.finish(connection, operation, response, event.event_id)
            if confirmed and clearance(connection, self, confirmed.proposal) != confirmed:
                raise AuthError("INSPECTION_AUTHORITY_INVALID", 409)
            authorized.recheck()
            if request.kind not in {"cancel"} and outcome != "already_started":
                self.valid_deadline(connection, after)
            return response

    def detail(self, token, project, identity, *, execution=False, version=None, request_id=None):
        ref = ResourceRef("inspection" if execution else "inspection_plan", identity)
        with self.authorization.resources(
            token, project, "task.read", (ref,), request_id=request_id
        ) as (connection, decisions):
            current = (get_execution if execution else get_plan)(
                connection, self.ns, project, identity
            )
            if (
                "PROJECT_MANAGER" not in decisions[0].project.roles
                and current["assignee_account_id"] != decisions[0].principal.account_id
            ):
                raise AuthError("AUTH_FORBIDDEN", 403)
            return public(
                (get_execution if execution else get_plan)(
                    connection, self.ns, project, identity, version=version
                )
            )

    def page(self, token, project, *, execution=False, limit=50, cursor=None, request_id=None):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        with self.authorization.resources(
            token,
            project,
            "task.read",
            (ResourceRef("inspection_collection", project),),
            request_id=request_id,
        ) as (connection, decisions):
            decision = decisions[0]
            context = canonical(
                {
                    "project": str(project),
                    "account": str(decision.principal.account_id),
                    "execution": execution,
                }
            )

            def signed(value):
                raw = str(value).encode()
                return base64.urlsafe_b64encode(
                    raw
                    + b"."
                    + hmac.digest(
                        self.auth.rate_key, b"citong-inspection-page-v1" + context + raw, "sha256"
                    )
                ).decode()

            after = UUID(int=0)
            if cursor:
                try:
                    raw = base64.b64decode(cursor, altchars=b"-_", validate=True)
                    after = UUID(raw[:-33].decode())
                    if raw[-33:-32] != b"." or not hmac.compare_digest(cursor, signed(after)):
                        raise ValueError
                except (ValueError, TypeError, UnicodeError):
                    raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None
            table = "inspection_executions" if execution else "inspection_plans"
            versions = "inspection_execution_versions" if execution else "inspection_plan_versions"
            identity = "execution_id" if execution else "plan_id"
            clause = (
                ""
                if "PROJECT_MANAGER" in decision.project.roles
                else " AND v.assignee_account_id=:a"
            )
            records = (
                connection.execute(
                    text(
                        f"SELECT h.id FROM {self.ns}.{table} h JOIN {self.ns}.{versions} v ON (v.project_id,v.{identity},v.version)=(h.project_id,h.id,h.current_version) WHERE h.project_id=:p AND h.id>:after"
                        + clause
                        + " ORDER BY h.id LIMIT :limit"
                    ),
                    {
                        "p": project,
                        "after": after,
                        "a": decision.principal.account_id,
                        "limit": limit + 1,
                    },
                )
                .scalars()
                .all()
            )
            reader = get_execution if execution else get_plan
            return {
                "items": [public(reader(connection, self.ns, project, i)) for i in records[:limit]],
                "next_cursor": signed(records[limit - 1]) if len(records) > limit else None,
                "evaluated_at": connection.execute(text("SELECT clock_timestamp()"))
                .scalar_one()
                .isoformat(),
            }
