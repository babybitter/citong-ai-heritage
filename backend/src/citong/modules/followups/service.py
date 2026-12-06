import hashlib
import re
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import ResourceRef
from citong.modules.conditions import data as conditions
from citong.modules.evidence.repository import read_snapshot
from citong.modules.followups import access
from citong.modules.followups.contracts import (
    AcceptFollowup,
    FollowupFeedback,
    FollowupResponse,
    FollowupSource,
)
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row
from citong.modules.reviews import data as reviews

TRANSITIONS = {
    "reassign": ({"unclaimed", "in_progress"}, "unclaimed"),
    "start": ({"unclaimed"}, "in_progress"),
    "feedback": ({"in_progress"}, "feedback_submitted"),
    "route": ({"feedback_submitted"}, "awaiting_acceptance"),
    "accept": ({"awaiting_acceptance"}, "professionally_checked"),
    "return": ({"awaiting_acceptance", "professionally_checked"}, "in_progress"),
    "close": ({"professionally_checked"}, "closed"),
    "cancel": (
        {"unclaimed", "in_progress", "feedback_submitted", "awaiting_acceptance"},
        "cancelled",
    ),
    "reopen": ({"closed", "cancelled"}, "unclaimed"),
}
COPY = (
    "assignee_account_id",
    "assignee_actor_id",
    "expert_account_id",
    "expert_actor_id",
    "due_at",
    "feedback",
    "missing_views",
    "acceptance",
)


def now(conn):
    return conn.scalar(text("SELECT clock_timestamp()"))


class FollowupService:
    def __init__(self, review_service):
        self.reviews = review_service
        self.conditions = review_service.conditions
        self.observations = review_service.observations
        self.auth, self.authorization = review_service.auth, review_service.authorization
        self.ns, self.schema = review_service.ns, review_service.schema
        self.policies = {k: access.Policy(self, k) for k in access.ACTIONS}
        for kind, policy in self.policies.items():
            self.authorization.command_policies["followup-" + kind] = policy
        for kind in ("followup", "followup_condition"):
            self.authorization.adapters[kind] = access.Adapter(self, kind)

    def check_actor(self, kind, principal, task):
        if kind in {"start", "feedback"}:
            expected = (task["assignee_account_id"], task["assignee_actor_id"])
        elif kind == "accept":
            expected = (task["expert_account_id"], task["expert_actor_id"])
        else:
            expected = (task["manager_account_id"], task["manager_actor_id"])
        if (
            principal.subject_kind != "person"
            or (principal.account_id, principal.actor_subject_id) != expected
        ):
            raise AuthError("AUTH_FORBIDDEN", 403)

    def report(self, task, at):
        value = {key: task[key] for key in FollowupResponse.model_fields if key in task}
        value.update(
            evaluated_at=at,
            overdue=task["due_at"] < at and task["state"] not in {"closed", "cancelled"},
        )
        return conditions.public(value)

    def read(self, token, project, task_id, version, request_id):
        with self.authorization.resources(
            token, project, "task.read", (ResourceRef("followup", task_id),), request_id=request_id
        ) as (conn, decisions):
            return self.report(
                access.current(self, conn, project, task_id, version), decisions[0].evaluated_at
            )

    def listing(self, token, project, overdue, limit, cursor, request_id, condition_id=None):
        if not 1 <= limit <= 100:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        auth = self.authorization
        with self.auth.transaction() as conn:
            identity = self.auth.locked_identity(conn, token)
            principal = auth._principal(conn, identity.account_id)
            context = auth._project(conn, principal, project)
            inputs = auth._lock_inputs(conn, principal, context)
            access.available(self, conn)
            lock_domain(conn, project)
            owner = UUID(
                bytes=hashlib.sha256(
                    project.bytes
                    + principal.account_id.bytes
                    + b"followups-v1"
                    + bytes([overdue])
                    + (condition_id.bytes if condition_id else b"")
                ).digest()[:16]
            )
            after = auth._decode_cursor(cursor, owner) if cursor else UUID(int=0)
            at = self.auth.recheck_locked_identity(conn, identity)
            sql = f"""SELECT t.id FROM {self.ns}.followup_tasks t JOIN {self.ns}.followup_task_versions v ON
                    (v.project_id,v.followup_id,v.version)=(t.project_id,t.id,t.current_version)
                    WHERE t.project_id=:p AND t.id>:after"""
            if overdue:
                sql += " AND v.due_at<:at AND v.state NOT IN ('closed','cancelled')"
            if condition_id:
                sql += " AND t.condition_id=:condition"
            rows = conn.scalars(
                text(sql + " ORDER BY t.id"),
                {"p": project, "after": after, "at": at, "condition": condition_id},
            )
            visible = []
            decisions = []
            for task_id in rows:
                facts = auth.adapters["followup"].resolve(conn, task_id, lock=True)
                try:
                    decision = auth._evaluate(principal, context, facts, "task.read", inputs, at)
                except AuthError as exc:
                    if exc.status in (403, 404):
                        continue
                    raise
                visible.append(access.current(self, conn, project, task_id))
                decisions.append(decision)
                if len(visible) > limit:
                    break
            at = self.auth.recheck_locked_identity(conn, identity)
            for decision in decisions:
                auth._evaluate(principal, context, decision.resource, "task.read", inputs, at)
            auth._event(
                conn,
                request_id,
                principal.account_id,
                project,
                "task.read",
                "allow",
                "ALLOWED",
                decisions=tuple(decisions),
            )
            return {
                "items": [self.report(v, at) for v in visible[:limit]],
                "next_cursor": auth._encode_cursor(visible[limit - 1]["id"], owner)
                if len(visible) > limit
                else None,
                "evaluated_at": at,
            }

    def comparison(self, token, p, task_id, version, side, request_id):
        with self.authorization.resources(
            token, p, "task.read", (ResourceRef("followup", task_id),), request_id=request_id
        ) as (conn, decisions):
            task = access.current(self, conn, p, task_id, version)
            stored = (
                task["baseline"] if side == "baseline" else (task["feedback"] or {}).get("source")
            )
            if not stored:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            source = FollowupSource.model_validate(stored)
            principal = decisions[0].principal
            self.require(conn, principal, p, "inspection", source.execution_id, "task.read")
            self.source(conn, p, source, task["point_id"], task["point_version"])
            observation = self.observations.observation(
                conn, p, source.observation_id, version=int(source.observation_version)
            )
            snapshot = read_snapshot(
                conn, schema=self.schema, project_id=p, snapshot_id=source.snapshot_id
            )
            files = []
            for item in snapshot["files"]:
                file, capture = item["file"], item["capture"]
                scale = conn.scalar(
                    text(f"""SELECT u.capture_claim->'quality'->>'scale' FROM {self.ns}.storage_objects o JOIN {self.ns}.upload_intents u
                     ON (u.project_id,u.id)=(o.project_id,o.upload_id) WHERE o.project_id=:p AND o.file_id=:f AND o.representation='original'"""),
                    {"p": p, "f": UUID(file["id"])},
                )
                files.append(
                    {
                        "file_id": file["id"],
                        "capture_id": capture["id"],
                        "sha256": file["sha256"],
                        "role": item["role"],
                        "captured_at": capture["captured_at"],
                        "capture_time_source": capture["capture_time_source"],
                        "source_kind": file["source_kind"],
                        "scale": scale if scale in {"present", "absent"} else "unknown",
                    }
                )
            annotations = [
                {k: a["annotation"][k] for k in ("annotation_id", "version", "coordinate_space_id")}
                for a in snapshot["annotations"]
            ]
            self.require(conn, principal, p, "inspection", source.execution_id, "task.read")
            return conditions.public(
                {
                    "project_id": p,
                    "followup_id": task_id,
                    "followup_version": version,
                    "source": stored,
                    "observed_at": observation["observed_at"],
                    "description": observation["visible_description"],
                    "limitations": observation["limitations"],
                    "files": files,
                    "annotations": annotations,
                }
            )

    def source(self, conn, p, source, point, version):
        facts, objects = conditions.evidence(
            self.conditions,
            conn,
            p,
            {
                "observation_id": source.observation_id,
                "observation_version": int(source.observation_version),
            },
        )
        if (
            facts["execution_id"],
            facts["snapshot_id"],
            facts["manifest_sha256"],
            facts["point_id"],
            facts["point_version"],
        ) != (source.execution_id, source.snapshot_id, source.manifest_sha256, point, version):
            raise AuthError("FOLLOWUP_EVIDENCE_MISSING", 409)
        return facts, objects

    def require(self, conn, principal, p, kind, resource_id, action):
        auth = self.authorization
        project = auth._project(conn, principal, p)
        facts = auth._facts(conn, (ResourceRef(kind, resource_id),), p, lock=True)[0]
        return auth._evaluate(
            principal,
            project,
            facts,
            action,
            auth._lock_inputs(conn, principal, project),
            now(conn),
        )

    def feedback_evidence(self, conn, p, task, feedback):
        facts, objects = self.source(
            conn, p, feedback.source, task["point_id"], task["point_version"]
        )
        snapshot = read_snapshot(
            conn, schema=self.schema, project_id=p, snapshot_id=feedback.source.snapshot_id
        )
        record = self.observations.observation(
            conn,
            p,
            feedback.source.observation_id,
            version=int(feedback.source.observation_version),
        )
        if (
            facts["current_observation_version"] != facts["version"]
            or record["author_account_id"] != task["assignee_account_id"]
            or record["bound_at"] < task["opened_at"]
        ):
            raise AuthError("FOLLOWUP_EVIDENCE_MISSING", 409)
        required = {r["view"]: r["role"] for r in task["requirements"]}
        files = {UUID(f["file"]["id"]): f for f in snapshot["files"]}
        for view in feedback.views:
            file = files.get(view.file_id)
            if view.view not in required or file is None or file["role"] != required[view.view]:
                raise AuthError("FOLLOWUP_EVIDENCE_MISSING", 409)
            capture = file["capture"]
            if (
                task["purpose"] == "recapture"
                and capture["time_certainty"] == "known"
                and datetime.fromisoformat(capture["captured_at"]) < task["opened_at"]
            ):
                raise AuthError("FOLLOWUP_EVIDENCE_MISSING", 409)
        stored = conn.execute(
            text(f"""SELECT count(*) FROM {self.ns}.storage_objects o JOIN {self.ns}.upload_intents u
            ON (u.project_id,u.id)=(o.project_id,o.upload_id) WHERE o.project_id=:p AND o.file_id=ANY(:files)
            AND u.account_id=:a AND u.actor_subject_id=:actor AND u.created_at>=:opened"""),
            {
                "p": p,
                "files": list(files),
                "a": task["assignee_account_id"],
                "actor": task["assignee_actor_id"],
                "opened": task["opened_at"],
            },
        ).scalar_one()
        if stored != len(files):
            raise AuthError("FOLLOWUP_EVIDENCE_MISSING", 409)
        return sorted(required.keys() - {v.view for v in feedback.views}), objects

    def validate_acceptance(self, conn, p, task, acceptance):
        item = reviews.current(self.reviews, conn, p, acceptance.review_id, lock=True)
        feedback = FollowupFeedback.model_validate(task["feedback"])
        source = feedback.source
        if (
            (
                item["version"],
                item["decision_id"],
                item["kind"],
                item["execution_id"],
                item["expert_account_id"],
                item["expert_actor_id"],
                item["professional_scope"],
            )
            != (
                int(acceptance.review_version),
                acceptance.decision_id,
                "inspection",
                source.execution_id,
                task["expert_account_id"],
                task["expert_actor_id"],
                task["professional_scope"],
            )
            or item["state"] not in {"confirmed", "corrected"}
            or not any(
                v["observation_id"] == str(source.observation_id)
                and str(v["version"]) == source.observation_version
                and v["snapshot_id"] == str(source.snapshot_id)
                and v["manifest_sha256"] == source.manifest_sha256
                for v in item["evidence"]["observations"]
            )
        ):
            raise AuthError("FOLLOWUP_ACCEPTANCE_INVALID", 409)
        auth = self.authorization
        principal = auth._principal(conn, task["expert_account_id"])
        project = auth._project(conn, principal, p)
        inputs = auth._lock_inputs(conn, principal, project)
        for kind, resource_id, action in (
            ("expert_review", acceptance.review_id, "review.decide"),
            ("followup", task["followup_id"], "followup.close.professional"),
        ):
            facts = auth.adapters[kind].resolve(conn, resource_id, lock=True)
            auth._evaluate(principal, project, facts, action, inputs, now(conn))
        if not item["valid_from"] <= now(conn) < item["valid_until"]:
            raise AuthError("FOLLOWUP_ACCEPTANCE_INVALID", 409)

    def assignee(self, conn, p, account, manager):
        found = self.reviews.inspections.assignee(conn, p, account)
        if found["assignee_actor_id"] == manager:
            raise AuthError("FOLLOWUP_STATE_CONFLICT", 409)
        return found["assignee_actor_id"]

    def prepare(self, conn, decision, request):
        p = decision.project.id
        action, body = request.kind, request.body
        principal = decision.principal
        task = None if action == "create" else access.current(self, conn, p, request.target)
        objects = []
        if task:
            self.check_actor(action, principal, task)
            if task["version"] != int(body.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if task["state"] not in TRANSITIONS[action][0]:
                raise AuthError("FOLLOWUP_STATE_CONFLICT", 409)
        if action in {"create", "reopen"}:
            if action == "reopen":
                if conn.scalar(
                    text(
                        f"SELECT id FROM {self.ns}.followup_tasks WHERE project_id=:p AND predecessor_id=:id"
                    ),
                    {"p": p, "id": task["id"]},
                ):
                    raise AuthError("FOLLOWUP_STATE_CONFLICT", 409)
                condition_id, point_id, point_version = (
                    task["condition_id"],
                    task["point_id"],
                    task["point_version"],
                )
                baseline = (
                    FollowupSource.model_validate(task["feedback"]["source"])
                    if task["feedback"]
                    else None
                )
            else:
                condition_id, point_id, point_version = (
                    body.condition_id,
                    body.point_id,
                    int(body.point_version),
                )
                baseline = body.baseline
            condition = conditions.condition(self.conditions, conn, p, condition_id, lock=True)
            self.require(
                conn, principal, p, "condition_scope", condition["asset_id"], "condition.read"
            )
            if action == "create" and condition["version"] != int(body.condition_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            chain = conditions.chain(self.conditions, conn, p, point_id, available=True)
            if (
                chain[0].kind != "point"
                or chain[0].version != point_version
                or condition["asset_id"] not in {a.asset_id for a in chain if a.kind == "component"}
                or condition["tracking_state"] not in {"draft", "tracking"}
            ):
                raise AuthError("FOLLOWUP_STATE_CONFLICT", 409)
            if baseline:
                self.require(conn, principal, p, "inspection", baseline.execution_id, "task.read")
                _, objects = self.source(conn, p, baseline, point_id, point_version)
                if action == "create" and not conn.scalar(
                    text(f"""SELECT EXISTS(SELECT 1 FROM {self.ns}.candidate_condition_links l JOIN {self.ns}.candidate_condition_link_versions v
                    ON (v.project_id,v.link_id,v.version)=(l.project_id,l.id,l.current_version) JOIN {self.ns}.observation_candidates c ON (c.project_id,c.id)=(l.project_id,l.candidate_id)
                    WHERE l.project_id=:p AND v.condition_id=:c AND v.relation_state='active' AND c.observation_id=:o AND c.observation_version=:v)"""),
                    {
                        "p": p,
                        "c": condition_id,
                        "o": baseline.observation_id,
                        "v": int(baseline.observation_version),
                    },
                ):
                    raise AuthError("FOLLOWUP_EVIDENCE_MISSING", 409)
            assignee = self.assignee(conn, p, body.assignee_account_id, principal.actor_subject_id)
            if body.due_at <= now(conn):
                raise AuthError("REQUEST_VALIDATION_FAILED", 422)
            head = {
                "condition_id": condition_id,
                "condition_version": condition["version"],
                "point_id": point_id,
                "point_version": point_version,
                "baseline": baseline.model_dump(mode="json") if baseline else None,
                "predecessor_id": task["id"] if task else None,
                "requirements": task["requirements"]
                if task
                else [r.model_dump() for r in body.requirements],
                "professional_scope": task["professional_scope"]
                if task
                else body.professional_scope,
                "purpose": task["purpose"] if task else body.purpose,
                "instructions": task["instructions"] if task else body.instructions,
                "manager_account_id": principal.account_id,
                "manager_actor_id": principal.actor_subject_id,
            }
            version = dict.fromkeys(COPY)
            version.update(
                assignee_account_id=body.assignee_account_id,
                assignee_actor_id=assignee,
                due_at=body.due_at,
                state="unclaimed",
                missing_views=[r["view"] for r in head["requirements"]],
            )
            return head, version, objects
        value = {k: task[k] for k in COPY}
        value["state"] = TRANSITIONS[action][1]
        if action == "reassign":
            if body.due_at <= now(conn):
                raise AuthError("REQUEST_VALIDATION_FAILED", 422)
            value.update(
                assignee_account_id=body.assignee_account_id,
                assignee_actor_id=self.assignee(
                    conn, p, body.assignee_account_id, task["manager_actor_id"]
                ),
                due_at=body.due_at,
            )
        if action == "feedback":
            self.require(conn, principal, p, "inspection", body.source.execution_id, "task.read")
            missing, objects = self.feedback_evidence(conn, p, task, body)
            value.update(
                feedback=body.model_dump(mode="json"),
                missing_views=missing,
                acceptance=None,
                expert_account_id=None,
                expert_actor_id=None,
            )
        if action == "route":
            expert = self.authorization._principal(conn, body.expert_account_id)
            project = self.authorization._project(conn, expert, p)
            if (
                "EXPERT" not in project.roles
                or expert.subject_kind != "person"
                or expert.identity_state != "verified"
                or expert.actor_subject_id in {task["assignee_actor_id"], task["manager_actor_id"]}
            ):
                raise AuthError("FOLLOWUP_ACCEPTANCE_INVALID", 409)
            value.update(
                expert_account_id=expert.account_id, expert_actor_id=expert.actor_subject_id
            )
        if action == "return":
            value.update(
                acceptance=None,
                expert_account_id=None,
                expert_actor_id=None,
                feedback=None,
                missing_views=[r["view"] for r in task["requirements"]],
            )
        if action in {"accept", "close"}:
            missing, objects = self.feedback_evidence(
                conn, p, task, FollowupFeedback.model_validate(task["feedback"])
            )
            if missing:
                raise AuthError("FOLLOWUP_EVIDENCE_MISSING", 409)
            checked = (
                body if action == "accept" else AcceptFollowup.model_validate(task["acceptance"])
            )
            self.validate_acceptance(conn, p, task, checked)
            value["acceptance"] = checked.model_dump(mode="json")
        return None, value, objects

    def execute(self, token, project, kind, target, body, key, request_id):
        if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,128}", key):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        ref = ResourceRef("followup_condition" if kind == "create" else "followup", target)
        fingerprint = hashlib.sha256(
            canonical({"kind": kind, "target": str(target), "body": body.model_dump(mode="json")})
        ).hexdigest()
        request = access.Request(kind, body, target, fingerprint, key)
        policy = self.policies[kind]

        def boundary():
            return self.authorization.command(
                token, project, "followup-" + kind, ref, request, request_id=request_id
            )

        with boundary() as (conn, auth):
            objects = (
                []
                if auth.lookup.operation_id
                else self.prepare(conn, auth.decisions[0], request)[2]
            )
            auth.recheck()
        if objects:
            self.observations.verify_objects(objects)
        with boundary() as (conn, auth):
            decision = auth.decisions[0]
            if auth.lookup.operation_id:
                old = row(
                    conn,
                    f"SELECT fingerprint,result FROM {self.ns}.followup_operations WHERE project_id=:p AND id=:id",
                    {"p": project, "id": auth.lookup.operation_id},
                )
                if old["fingerprint"] != fingerprint:
                    raise AuthError("FOLLOWUP_IDEMPOTENCY_CONFLICT", 409)
                if kind == "close":
                    task = access.current(self, conn, project, target)
                    self.validate_acceptance(
                        conn, project, task, AcceptFollowup.model_validate(task["acceptance"])
                    )
                auth.recheck()
                return old["result"]
            head, value, final_objects = self.prepare(conn, decision, request)
            if final_objects != objects:
                raise AuthError("FOLLOWUP_EVIDENCE_MISSING", 409)
            actor = decision.principal
            operation = uuid4()
            if head:
                identity, version = uuid4(), 1
                self.reviews.insert(
                    conn,
                    "followup_tasks",
                    dict(head, id=identity, project_id=project),
                    json_fields=("baseline", "requirements"),
                )
            else:
                identity, version = target, int(body.expected_version) + 1
                conn.execute(
                    text(
                        f"UPDATE {self.ns}.followup_tasks SET current_version=:v WHERE project_id=:p AND id=:id"
                    ),
                    {"p": project, "id": target, "v": version},
                )
            if head or kind in {"reassign", "route", "return"}:
                if kind in {"reassign", "return"}:
                    access.revoke_dispatch(
                        self,
                        conn,
                        project,
                        identity,
                        "followup.feedback"
                        if kind == "reassign"
                        else "followup.close.professional",
                    )
                if head or kind == "reassign":
                    expiry = access.dispatch_deadline(self, conn, project, decision)
                    access.assign(
                        self,
                        conn,
                        decision,
                        identity,
                        value["assignee_account_id"],
                        "followup.feedback",
                        expiry,
                    )
                    if head:
                        access.assign(
                            self,
                            conn,
                            decision,
                            identity,
                            actor.account_id,
                            "followup.close.checked",
                            expiry,
                        )
                if kind == "route":
                    access.assign(
                        self,
                        conn,
                        decision,
                        identity,
                        value["expert_account_id"],
                        "followup.close.professional",
                        access.dispatch_deadline(self, conn, project, decision),
                    )
            self.reviews.insert(
                conn,
                "followup_task_versions",
                dict(
                    value,
                    project_id=project,
                    followup_id=identity,
                    version=version,
                    operation=kind,
                    changed_by_account_id=actor.account_id,
                    changed_by_actor_id=actor.actor_subject_id,
                    reason=body.reason,
                ),
                json_fields=("feedback", "acceptance"),
            )
            result = {
                "operation_id": str(operation),
                "state": "succeeded",
                "result": {
                    "followup_id": str(identity),
                    "version": str(version),
                    "state": value["state"],
                },
            }
            self.reviews.insert(
                conn,
                "followup_operations",
                {
                    "id": operation,
                    "project_id": project,
                    "account_id": actor.account_id,
                    "actor_subject_id": actor.actor_subject_id,
                    "key_digest": policy.digest(request),
                    "fingerprint": fingerprint,
                    "request_id": request_id,
                    "followup_id": identity,
                    "version": version,
                    "result": result,
                },
                json_fields=("result",),
            )
            auth.recheck()
            return result
