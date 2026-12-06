import base64
import hashlib
import hmac
import re
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.infrastructure.tracing import TraceContext, run_traced
from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import CommandLookup, ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row
from citong.modules.jobs import repository as repo
from citong.modules.jobs.models import (
    DISALLOWED_JOB_ACTIONS,
    CancelJobCommand,
    ClaimedJob,
    JobExecutionResult,
    JobKindSpec,
    RetryableJobError,
    RetryJobCommand,
    RetryPolicy,
    SubmitJobCommand,
    TerminalJobError,
)
from citong.modules.jobs.queue import RedisJobQueue

KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,128}")
JOB_COLLECTION_ACTIONS = frozenset(
    {
        "task.read",
        "analysis.request",
        "capture.execute",
        "sop.draft",
        "sop.review",
        "report.draft",
    }
)
COMMAND_ACTIONS = ("analysis.request", "capture.execute", "sop.draft", "sop.review", "report.draft")


def _parse_key(key: str) -> str:
    if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    return key


def _digest_key(rate_key: bytes, key: str) -> str:
    return hmac.digest(
        rate_key, b"citong-job-idempotency-v1\0" + key.encode("ascii"), "sha256"
    ).hex()


class JobCollectionAdapter:
    def __init__(self, service):
        self.service = service

    def resolve(self, conn, identity: UUID, *, lock: bool) -> ResourceFacts | None:
        ns = self.service.ns
        found = conn.execute(
            text(f"SELECT id FROM {ns}.projects WHERE id=:id"), {"id": identity}
        ).scalar_one_or_none()
        if found is None:
            return None
        return ResourceFacts(
            ResourceRef("job_collection", identity),
            identity,
            1,
            JOB_COLLECTION_ACTIONS,
            "metadata",
            professional_required=False,
        )

    def list_ids(self, conn, project_id: UUID) -> list[UUID]:
        return [project_id]


class BackgroundJobAdapter:
    def __init__(self, service):
        self.service = service

    def resolve(self, conn, identity: UUID, *, lock: bool) -> ResourceFacts | None:
        ns = repo.ensure_jobs_schema(conn, self.service.schema)
        sql = f"SELECT * FROM {ns}.background_jobs WHERE id=:id"
        if lock:
            sql += " FOR UPDATE"
        item = row(conn, sql, {"id": identity})
        if item is None:
            return None
        return ResourceFacts(
            ResourceRef("background_job", identity),
            item["project_id"],
            item["version"],
            frozenset({"task.read", item["required_action"]}),
            "metadata",
            professional_required=False,
        )

    def list_ids(self, conn, project_id: UUID) -> list[UUID]:
        ns = repo.ensure_jobs_schema(conn, self.service.schema)
        return (
            conn.execute(
                text(f"SELECT id FROM {ns}.background_jobs WHERE project_id=:p ORDER BY id"),
                {"p": project_id},
            )
            .scalars()
            .all()
        )


class _SubmitWrite:
    def __init__(
        self,
        *,
        job_kind: str,
        target_kind: str,
        target_id: UUID,
        authority_refs: tuple[ResourceRef, ...],
        key_digest: str,
        fingerprint: str,
    ):
        self.job_kind = job_kind
        self.target_kind = target_kind
        self.target_id = target_id
        self.authority_refs = authority_refs
        self.key_digest = key_digest
        self.fingerprint = fingerprint


class _JobCommandWrite:
    def __init__(self, *, op_kind: str, key_digest: str, fingerprint: str):
        self.op_kind = op_kind
        self.key_digest = key_digest
        self.fingerprint = fingerprint


class _SubmitPolicy:
    def __init__(self, service, action: str):
        self.service = service
        self.action = action

    def lock_scope_and_lookup(self, conn, scope, request: _SubmitWrite) -> CommandLookup:
        lock_domain(conn, scope.project_id)
        ns = repo.ensure_jobs_schema(conn, self.service.schema)
        prior = repo.find_job_by_idempotency(
            conn,
            ns,
            project_id=scope.project_id,
            initiator_account_id=scope.account_id,
            job_kind=request.job_kind,
            target_kind=request.target_kind,
            target_id=request.target_id,
            key_digest=request.key_digest,
        )
        if prior is None:
            return CommandLookup(scope, request.authority_refs, None, "new")
        state = (
            "in_progress"
            if prior["status"] in {"queued", "running"}
            else ("succeeded" if prior["status"] == "succeeded" else "rejected")
        )
        return CommandLookup(scope, request.authority_refs, prior["operation_id"], state)

    def check_result_visibility(self, conn, lookup: CommandLookup, decisions) -> None:
        ns = repo.ensure_jobs_schema(conn, self.service.schema)
        prior = repo.find_job_by_operation(conn, ns, lookup.operation_id)
        if (
            prior is None
            or prior["project_id"] != lookup.scope.project_id
            or prior["initiator_account_id"] != lookup.scope.account_id
            or prior["initiator_actor_id"] != lookup.scope.actor_subject_id
        ):
            raise AuthError("RESOURCE_UNAVAILABLE", 404)


class _JobActionPolicy:
    def __init__(self, service, op_kind: str, action: str):
        self.service = service
        self.op_kind = op_kind
        self.action = action

    def lock_scope_and_lookup(self, conn, scope, request: _JobCommandWrite) -> CommandLookup:
        lock_domain(conn, scope.project_id)
        ns = repo.ensure_jobs_schema(conn, self.service.schema)
        found = row(
            conn,
            f"SELECT k.id,k.event_id,j.status FROM {ns}.background_job_command_keys k "
            f"JOIN {ns}.background_jobs j ON j.id=k.job_id "
            "WHERE k.project_id=:p AND k.account_id=:a AND k.actor_id=:actor "
            "AND k.job_id=:job AND k.action=:act AND k.key_digest=:kd",
            {
                "p": scope.project_id,
                "a": scope.account_id,
                "actor": scope.actor_subject_id,
                "job": scope.target.id,
                "act": self.op_kind,
                "kd": request.key_digest,
            },
        )
        if found is None:
            return CommandLookup(scope, (scope.target,), None, "new")
        state = (
            "in_progress"
            if found["status"] in {"queued", "running"}
            else ("succeeded" if found["status"] == "succeeded" else "rejected")
        )
        return CommandLookup(scope, (scope.target,), found["id"], state)

    def check_result_visibility(self, conn, lookup: CommandLookup, decisions) -> None:
        ns = repo.ensure_jobs_schema(conn, self.service.schema)
        found = row(
            conn,
            f"SELECT * FROM {ns}.background_job_command_keys WHERE id=:id",
            {"id": lookup.operation_id},
        )
        if (
            found is None
            or found["project_id"] != lookup.scope.project_id
            or found["account_id"] != lookup.scope.account_id
            or found["actor_id"] != lookup.scope.actor_subject_id
        ):
            raise AuthError("RESOURCE_UNAVAILABLE", 404)


def checkpoint_verify_handler(claimed: ClaimedJob) -> JobExecutionResult:
    digest = hashlib.sha256(canonical(claimed.input_snapshot)).hexdigest()
    payload = {
        "job_kind": claimed.job_kind,
        "input_digest": digest,
        "checkpoint_verified": True,
        "run_id": str(claimed.run_id),
        "attempt_no": claimed.attempt_count,
    }
    return JobExecutionResult(
        result_payload=payload,
        result_key=f"checkpoint:{claimed.job_id}",
        result_summary={"input_digest": digest, "checkpoint_verified": True},
    )


def _checkpoint_noop_handler(claimed: ClaimedJob) -> JobExecutionResult:
    return checkpoint_verify_handler(claimed)


class JobService:
    def __init__(
        self,
        authorization,
        *,
        queue: RedisJobQueue | None = None,
        register_defaults: bool = True,
    ):
        self.authorization = authorization
        self.auth = authorization.auth
        self.ns = authorization.ns
        self.schema = self.auth.settings.auth_schema
        self.settings = self.auth.settings
        self.queue = queue
        if self.queue is None and self.settings.redis_url is not None:
            self.queue = RedisJobQueue(self.settings.redis_url.get_secret_value(), self.schema)
        self.kinds: dict[str, JobKindSpec] = {}
        authorization.adapters["job_collection"] = JobCollectionAdapter(self)
        authorization.adapters["background_job"] = BackgroundJobAdapter(self)
        for action in COMMAND_ACTIONS:
            authorization.command_policies[f"job-submit-{action}"] = _SubmitPolicy(self, action)
            authorization.command_policies[f"job-cancel-{action}"] = _JobActionPolicy(
                self, "cancel", action
            )
            authorization.command_policies[f"job-retry-{action}"] = _JobActionPolicy(
                self, "retry", action
            )
        if register_defaults:
            self.register_kind(
                JobKindSpec(
                    kind="checkpoint.verify",
                    required_action="analysis.request",
                    handler=checkpoint_verify_handler,
                    default_retry=RetryPolicy(
                        max_attempts=3, initial_backoff_ms=50, lease_seconds=30
                    ),
                )
            )

    def register_kind(self, spec: JobKindSpec) -> None:
        if (
            spec.required_action not in COMMAND_ACTIONS
            or spec.required_action in DISALLOWED_JOB_ACTIONS
        ):
            raise ValueError("invalid_job_required_action")
        self.kinds[spec.kind] = spec

    def _require_queue(self) -> RedisJobQueue:
        if self.queue is None:
            raise AuthError("JOB_UNAVAILABLE", 503)
        return self.queue

    def _public_job(
        self, item: dict, *, result_row: dict | None = None, can_manage: bool = False
    ) -> dict:
        actions = []
        if can_manage:
            if item["status"] in {"queued", "running"}:
                actions.append("cancel")
            elif item["status"] == "failed":
                actions.append("retry")
        payload = {
            "id": str(item["id"]),
            "project_id": str(item["project_id"]),
            "operation_id": str(item["operation_id"]),
            "job_kind": item["job_kind"],
            "required_action": item["required_action"],
            "target_kind": item["target_kind"],
            "target_id": str(item["target_id"]),
            "status": item["status"],
            "version": str(item["version"]),
            "fencing_token": str(item["fencing_token"]),
            "cancel_generation": str(item["cancel_generation"]),
            "attempt_count": item["attempt_count"],
            "max_attempts": item["max_attempts"],
            "available_at": item["available_at"].astimezone(UTC).isoformat(),
            "request_id": str(item["request_id"]),
            "correlation_id": str(item["correlation_id"]),
            "last_run_id": str(item["last_run_id"]) if item["last_run_id"] else None,
            "last_attempt_id": str(item["last_attempt_id"]) if item["last_attempt_id"] else None,
            "last_error_code": item["last_error_code"],
            "last_error_summary": item["last_error_summary"],
            "result_summary": item["result_summary"],
            "result": result_row["result_payload"] if result_row else None,
            "result_digest": result_row["result_digest"] if result_row else None,
            "created_at": item["created_at"].astimezone(UTC).isoformat(),
            "updated_at": item["updated_at"].astimezone(UTC).isoformat(),
            "started_at": item["started_at"].astimezone(UTC).isoformat()
            if item["started_at"]
            else None,
            "completed_at": item["completed_at"].astimezone(UTC).isoformat()
            if item["completed_at"]
            else None,
            "failed_at": item["failed_at"].astimezone(UTC).isoformat()
            if item["failed_at"]
            else None,
            "cancelled_at": item["cancelled_at"].astimezone(UTC).isoformat()
            if item["cancelled_at"]
            else None,
            "cancel_reason": item["cancel_reason"],
            "allowed_actions": actions,
        }
        return payload

    def _public_event(self, ev: dict) -> dict:
        return {
            "id": str(ev["id"]),
            "seq": ev["seq"],
            "job_id": str(ev["job_id"]),
            "event_type": ev["event_type"],
            "job_status": ev["job_status"],
            "job_version": str(ev["job_version"]),
            "fencing_token": str(ev["fencing_token"]),
            "attempt_no": ev["attempt_no"],
            "run_id": str(ev["run_id"]) if ev["run_id"] else None,
            "attempt_id": str(ev["attempt_id"]) if ev["attempt_id"] else None,
            "request_id": str(ev["request_id"]),
            "correlation_id": str(ev["correlation_id"]),
            "operation_id": str(ev["operation_id"]),
            "actor_account_id": str(ev["actor_account_id"]) if ev["actor_account_id"] else None,
            "reason_code": ev["reason_code"],
            "detail": dict(ev["detail"]),
            "occurred_at": ev["occurred_at"].astimezone(UTC).isoformat(),
        }

    def _public_attempt(self, att: dict) -> dict:
        return {
            "id": str(att["id"]),
            "attempt_no": att["attempt_no"],
            "run_id": str(att["run_id"]),
            "fencing_token": str(att["fencing_token"]),
            "worker_id": att["worker_id"],
            "status": att["status"],
            "error_code": att["error_code"],
            "request_id": str(att["request_id"]),
            "correlation_id": str(att["correlation_id"]),
            "operation_id": str(att["operation_id"]),
            "started_at": att["started_at"].astimezone(UTC).isoformat(),
            "finished_at": att["finished_at"].astimezone(UTC).isoformat()
            if att["finished_at"]
            else None,
        }

    def _check_access(self, item: dict, decision) -> bool:
        is_owner = item["initiator_account_id"] == decision.principal.account_id
        is_manager = "PROJECT_MANAGER" in decision.project.roles
        if not (is_owner or is_manager):
            raise AuthError("AUTH_FORBIDDEN", 403)
        return is_owner or is_manager

    def flush_outbox(self, *, limit: int = 100, strict: bool = False) -> int:
        queue = self.queue
        if queue is None:
            if strict:
                raise AuthError("JOB_UNAVAILABLE", 503)
            return 0
        pushed = 0
        with self.auth.transaction() as conn:
            ns = repo.ensure_jobs_schema(conn, self.schema)
            rows = (
                conn.execute(
                    text(
                        f"SELECT * FROM {ns}.background_job_outbox "
                        "WHERE published_at IS NULL "
                        "ORDER BY seq ASC FOR UPDATE SKIP LOCKED LIMIT :lim"
                    ),
                    {"lim": limit},
                )
                .mappings()
                .all()
            )
            now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
            for item in rows:
                try:
                    queue.push(dict(item["envelope"]), now=now)
                except AuthError:
                    conn.execute(
                        text(
                            f"UPDATE {ns}.background_job_outbox SET "
                            "publish_attempts=publish_attempts+1, last_error_code='JOB_QUEUE_UNAVAILABLE' "
                            "WHERE id=:id"
                        ),
                        {"id": item["id"]},
                    )
                    if strict:
                        raise
                    continue
                conn.execute(
                    text(
                        f"UPDATE {ns}.background_job_outbox SET "
                        "published_at=:now, publish_attempts=publish_attempts+1, last_error_code=NULL "
                        "WHERE id=:id"
                    ),
                    {"now": now, "id": item["id"]},
                )
                pushed += 1
        return pushed

    def submit(
        self,
        token: str | None,
        project_id: UUID,
        command: SubmitJobCommand,
        *,
        key: str,
        request_id: UUID,
        correlation_id: UUID | None = None,
        extra_authority_refs: tuple[ResourceRef, ...] = (),
        expected_versions: dict[ResourceRef, int] | None = None,
    ) -> dict:
        _parse_key(key)
        spec = self.kinds.get(command.job_kind)
        if spec is None:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if command.target_kind not in spec.allowed_target_kinds:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if spec.server_retry_policy and (
            command.max_attempts is not None or command.lease_seconds is not None
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        queue = self._require_queue()
        target_id = command.target_id or project_id
        if command.target_kind == "job_collection" and command.target_id not in (None, project_id):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        target_ref = ResourceRef(command.target_kind, target_id)
        authority_refs = tuple(dict.fromkeys((target_ref, *extra_authority_refs)))
        retry_policy = spec.default_retry.model_copy(
            update={
                k: v
                for k, v in {
                    "max_attempts": command.max_attempts,
                    "lease_seconds": command.lease_seconds,
                }.items()
                if v is not None
            }
        )
        frozen_input = {
            "job_kind": command.job_kind,
            "target_kind": command.target_kind,
            "target_id": str(target_id),
            "payload": command.payload,
            "retry_policy": retry_policy.model_dump(mode="json"),
            "reason": command.reason,
        }
        fingerprint = hashlib.sha256(canonical(frozen_input)).hexdigest()
        key_digest = _digest_key(self.auth.rate_key, key)
        write_req = _SubmitWrite(
            job_kind=command.job_kind,
            target_kind=command.target_kind,
            target_id=target_id,
            authority_refs=authority_refs,
            key_digest=key_digest,
            fingerprint=fingerprint,
        )
        corr_id = correlation_id or request_id
        job_row = None
        result_row = None
        with self.authorization.command(
            token,
            project_id,
            f"job-submit-{spec.required_action}",
            target_ref,
            write_req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_jobs_schema(conn, self.schema)
            if authorized.lookup.operation_id is not None:
                prior = repo.find_job_by_operation(
                    conn, ns, authorized.lookup.operation_id, lock=True
                )
                if prior is None:
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
                if prior["input_digest"] != fingerprint:
                    raise AuthError("JOB_IDEMPOTENCY_CONFLICT", 409)
                authorized.recheck()
                result_row = repo.find_job_result(conn, ns, prior["id"])
                job_row = dict(prior)
            else:
                scope_digest = hashlib.sha256(
                    canonical(
                        {
                            "project_id": str(project_id),
                            "account_id": str(decision.principal.account_id),
                            "actor_id": str(decision.principal.actor_subject_id),
                            "job_kind": command.job_kind,
                            "target_kind": command.target_kind,
                            "target_id": str(target_id),
                        }
                    )
                ).hexdigest()
                serialized_refs = [{"kind": ref.kind, "id": str(ref.id)} for ref in authority_refs]
                serialized_versions = {
                    f"{d.resource.ref.kind}:{d.resource.ref.id}": (
                        expected_versions[d.resource.ref]
                        if expected_versions and d.resource.ref in expected_versions
                        else d.resource.version
                    )
                    for d in authorized.decisions
                }
                if expected_versions:
                    for d in authorized.decisions:
                        if d.resource.ref in expected_versions and (
                            expected_versions[d.resource.ref] != d.resource.version
                        ):
                            raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
                if spec.pin_payload:
                    frozen_input["payload"] = spec.pin_payload(
                        conn, project_id, target_id, decision.principal.account_id, command.payload
                    )
                job_row = dict(
                    repo.create_job_with_outbox(
                        conn,
                        ns,
                        project_id=project_id,
                        operation_id=uuid4(),
                        job_kind=command.job_kind,
                        required_action=spec.required_action,
                        target_kind=command.target_kind,
                        target_id=target_id,
                        authority_refs=serialized_refs,
                        expected_versions=serialized_versions,
                        initiator_account_id=decision.principal.account_id,
                        initiator_actor_id=decision.principal.actor_subject_id,
                        initiator_membership_id=decision.project.membership_id,
                        authorization_version=decision.project.authorization_version,
                        authorization_input_ids=list(decision.input_record_ids),
                        idempotency_scope_digest=scope_digest,
                        idempotency_key_id="k1",
                        idempotency_key_digest=key_digest,
                        input_snapshot=frozen_input,
                        input_digest=fingerprint,
                        retry_policy=retry_policy,
                        request_id=request_id,
                        correlation_id=corr_id,
                        queue_name=queue.ready_key,
                        reason=command.reason,
                    )
                )
        self.flush_outbox(strict=False)
        return self._public_job(job_row, result_row=result_row, can_manage=True)

    def _cursor_encode(self, created_at: datetime, job_id: UUID, account_id: UUID) -> str:
        payload = f"{account_id}:{created_at.astimezone(UTC).isoformat()}:{job_id}"
        sig = hmac.digest(
            self.auth.rate_key, b"citong-job-cursor-v1\0" + payload.encode(), "sha256"
        ).hex()
        return base64.urlsafe_b64encode(f"{payload}:{sig}".encode()).decode()

    def _cursor_decode(self, cursor: str, account_id: UUID) -> tuple[datetime, UUID]:
        try:
            decoded = base64.urlsafe_b64decode(cursor).decode()
            acc, ts, jid, _sig = decoded.rsplit(":", 3)
            dt = datetime.fromisoformat(ts).astimezone(UTC)
            uid = UUID(jid)
            if acc != str(account_id) or not hmac.compare_digest(
                cursor, self._cursor_encode(dt, uid, account_id)
            ):
                raise ValueError
            return dt, uid
        except (ValueError, UnicodeError):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None

    def listing(
        self,
        token: str | None,
        project_id: UUID,
        *,
        limit: int = 50,
        cursor: str | None = None,
        status: str | None = None,
        request_id: UUID | None = None,
    ) -> dict:
        if status is not None and status not in {
            "queued",
            "running",
            "succeeded",
            "failed",
            "cancelled",
        }:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        with self.authorization.resources(
            token,
            project_id,
            "task.read",
            (ResourceRef("job_collection", project_id),),
            request_id=request_id,
        ) as (conn, decisions):
            decision = decisions[0]
            ns = repo.ensure_jobs_schema(conn, self.schema)
            after = (
                self._cursor_decode(cursor, decision.principal.account_id)
                if cursor is not None
                else None
            )
            is_manager = "PROJECT_MANAGER" in decision.project.roles
            clauses = ["project_id=:p"]
            params = {"p": project_id, "lim": limit + 1}
            if not is_manager:
                clauses.append("initiator_account_id=:acc")
                params["acc"] = decision.principal.account_id
            if status is not None:
                clauses.append("status=:st")
                params["st"] = status
            if after is not None:
                clauses.append("(created_at < :cts OR (created_at = :cts AND id < :cid))")
                params["cts"] = after[0]
                params["cid"] = after[1]
            sql = (
                f"SELECT * FROM {ns}.background_jobs WHERE "
                + " AND ".join(clauses)
                + " ORDER BY created_at DESC, id DESC LIMIT :lim"
            )
            rows = conn.execute(text(sql), params).mappings().all()
            page = rows[:limit]
            next_cursor = (
                self._cursor_encode(
                    page[-1]["created_at"], page[-1]["id"], decision.principal.account_id
                )
                if len(rows) > limit
                else None
            )
            return {
                "items": [self._public_job(dict(r), can_manage=True) for r in page],
                "next_cursor": next_cursor,
                "evaluated_at": decision.evaluated_at.astimezone(UTC).isoformat(),
            }

    def detail(
        self,
        token: str | None,
        project_id: UUID,
        job_id: UUID,
        *,
        request_id: UUID | None = None,
    ) -> dict:
        with self.authorization.resources(
            token,
            project_id,
            "task.read",
            (ResourceRef("background_job", job_id),),
            request_id=request_id,
        ) as (conn, decisions):
            decision = decisions[0]
            ns = repo.ensure_jobs_schema(conn, self.schema)
            item = repo.find_job(conn, ns, project_id, job_id)
            if item is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            self._check_access(item, decision)
            result_row = repo.find_job_result(conn, ns, job_id)
            events = [
                self._public_event(dict(ev))
                for ev in repo.list_job_events(conn, ns, project_id, job_id)
            ]
            attempts = [
                self._public_attempt(dict(att))
                for att in repo.list_job_attempts(conn, ns, project_id, job_id)
            ]
            data = self._public_job(
                dict(item), result_row=dict(result_row) if result_row else None, can_manage=True
            )
            data["events"] = events
            data["attempts"] = attempts
            return data

    def events(
        self,
        token: str | None,
        project_id: UUID,
        job_id: UUID,
        *,
        request_id: UUID | None = None,
    ) -> dict:
        with self.authorization.resources(
            token,
            project_id,
            "task.read",
            (ResourceRef("background_job", job_id),),
            request_id=request_id,
        ) as (conn, decisions):
            decision = decisions[0]
            ns = repo.ensure_jobs_schema(conn, self.schema)
            item = repo.find_job(conn, ns, project_id, job_id)
            if item is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            self._check_access(item, decision)
            rows = repo.list_job_events(conn, ns, project_id, job_id)
            return {
                "job_id": str(job_id),
                "items": [self._public_event(dict(ev)) for ev in rows],
                "evaluated_at": decision.evaluated_at.astimezone(UTC).isoformat(),
            }

    def _job_required_action(self, project_id: UUID, job_id: UUID) -> str:
        with self.auth.transaction() as conn:
            ns = repo.ensure_jobs_schema(conn, self.schema)
            found = row(
                conn,
                f"SELECT project_id, required_action FROM {ns}.background_jobs WHERE id=:id",
                {"id": job_id},
            )
            if found is None or found["project_id"] != project_id:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            return found["required_action"]

    def cancel(
        self,
        token: str | None,
        project_id: UUID,
        job_id: UUID,
        command: CancelJobCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        _parse_key(key)
        action = self._job_required_action(project_id, job_id)
        if action not in COMMAND_ACTIONS:
            raise AuthError("JOB_STATE_CONFLICT", 409)
        key_digest = _digest_key(self.auth.rate_key, f"cancel:{job_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {"op": "cancel", "job_id": str(job_id), "cmd": command.model_dump(mode="json")}
            )
        ).hexdigest()
        req = _JobCommandWrite(op_kind="cancel", key_digest=key_digest, fingerprint=fingerprint)
        result_row = None
        job_row = None
        with self.authorization.command(
            token,
            project_id,
            f"job-cancel-{action}",
            ResourceRef("background_job", job_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_jobs_schema(conn, self.schema)
            current = repo.find_job(conn, ns, project_id, job_id, lock=True)
            if current is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            self._check_access(current, decision)
            if authorized.lookup.operation_id is not None:
                cmd_row = row(
                    conn,
                    f"SELECT * FROM {ns}.background_job_command_keys WHERE id=:id",
                    {"id": authorized.lookup.operation_id},
                )
                if cmd_row["fingerprint"] != fingerprint:
                    raise AuthError("JOB_IDEMPOTENCY_CONFLICT", 409)
                authorized.recheck()
                result_row = repo.find_job_result(conn, ns, job_id)
                job_row = dict(current)
            else:
                if current["version"] != int(command.expected_version):
                    raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
                if current["status"] not in {"queued", "running"}:
                    raise AuthError("JOB_STATE_CONFLICT", 409)
                now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
                new_ver = current["version"] + 1
                new_fence = current["fencing_token"] + 1
                new_cgen = current["cancel_generation"] + 1
                if current["last_attempt_id"]:
                    conn.execute(
                        text(
                            f"UPDATE {ns}.background_job_attempts SET "
                            "status='stale_rejected', error_code='JOB_CANCELLED', finished_at=:now "
                            "WHERE id=:att AND status='running'"
                        ),
                        {"now": now, "att": current["last_attempt_id"]},
                    )
                conn.execute(
                    text(
                        f"UPDATE {ns}.background_jobs SET "
                        "status='cancelled', version=:ver, fencing_token=:fence, "
                        "cancel_generation=:cgen, lease_id=NULL, lease_until=NULL, "
                        "claimed_by_worker=NULL, cancelled_at=:now, cancelled_by_account_id=:acc, "
                        "cancel_reason=:reason, updated_at=:now WHERE id=:id"
                    ),
                    {
                        "ver": new_ver,
                        "fence": new_fence,
                        "cgen": new_cgen,
                        "now": now,
                        "acc": decision.principal.account_id,
                        "reason": command.reason,
                        "id": job_id,
                    },
                )
                ev_id = repo.append_job_event(
                    conn,
                    ns,
                    project_id=project_id,
                    job_id=job_id,
                    event_type="cancelled",
                    job_status="cancelled",
                    job_version=new_ver,
                    fencing_token=new_fence,
                    attempt_no=current["attempt_count"],
                    run_id=current["last_run_id"],
                    attempt_id=current["last_attempt_id"],
                    request_id=request_id,
                    correlation_id=current["correlation_id"],
                    operation_id=current["operation_id"],
                    actor_account_id=decision.principal.account_id,
                    reason_code="JOB_CANCELLED",
                    detail={"cancel_generation": new_cgen, "reason": command.reason},
                )
                conn.execute(
                    text(
                        f"INSERT INTO {ns}.background_job_command_keys ("
                        "id, project_id, job_id, account_id, actor_id, action, "
                        "key_digest, fingerprint, event_id"
                        ") VALUES (:id, :p, :job, :acc, :actor, 'cancel', :kd, :fp, :ev)"
                    ),
                    {
                        "id": uuid4(),
                        "p": project_id,
                        "job": job_id,
                        "acc": decision.principal.account_id,
                        "actor": decision.principal.actor_subject_id,
                        "kd": key_digest,
                        "fp": fingerprint,
                        "ev": ev_id,
                    },
                )
                job_row = dict(repo.find_job(conn, ns, project_id, job_id))
        return self._public_job(job_row, result_row=result_row, can_manage=True)

    def retry(
        self,
        token: str | None,
        project_id: UUID,
        job_id: UUID,
        command: RetryJobCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        _parse_key(key)
        action = self._job_required_action(project_id, job_id)
        if action not in COMMAND_ACTIONS:
            raise AuthError("JOB_STATE_CONFLICT", 409)
        queue = self._require_queue()
        key_digest = _digest_key(self.auth.rate_key, f"retry:{job_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {"op": "retry", "job_id": str(job_id), "cmd": command.model_dump(mode="json")}
            )
        ).hexdigest()
        req = _JobCommandWrite(op_kind="retry", key_digest=key_digest, fingerprint=fingerprint)
        result_row = None
        job_row = None
        with self.authorization.command(
            token,
            project_id,
            f"job-retry-{action}",
            ResourceRef("background_job", job_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_jobs_schema(conn, self.schema)
            current = repo.find_job(conn, ns, project_id, job_id, lock=True)
            if current is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            self._check_access(current, decision)
            if authorized.lookup.operation_id is not None:
                cmd_row = row(
                    conn,
                    f"SELECT * FROM {ns}.background_job_command_keys WHERE id=:id",
                    {"id": authorized.lookup.operation_id},
                )
                if cmd_row["fingerprint"] != fingerprint:
                    raise AuthError("JOB_IDEMPOTENCY_CONFLICT", 409)
                authorized.recheck()
                result_row = repo.find_job_result(conn, ns, job_id)
                job_row = dict(current)
            else:
                if current["version"] != int(command.expected_version):
                    raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
                if current["status"] != "failed":
                    raise AuthError("JOB_STATE_CONFLICT", 409)
                new_max = min(
                    20,
                    max(current["max_attempts"], current["attempt_count"])
                    + command.additional_attempts,
                )
                if new_max <= current["attempt_count"]:
                    raise AuthError("JOB_STATE_CONFLICT", 409)
                now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
                new_ver = current["version"] + 1
                new_fence = current["fencing_token"] + 1
                conn.execute(
                    text(
                        f"UPDATE {ns}.background_jobs SET "
                        "status='queued', version=:ver, fencing_token=:fence, "
                        "max_attempts=:mmax, available_at=:now, failed_at=NULL, "
                        "last_error_code=NULL, last_error_summary=NULL, updated_at=:now "
                        "WHERE id=:id"
                    ),
                    {"ver": new_ver, "fence": new_fence, "mmax": new_max, "now": now, "id": job_id},
                )
                ev_id = repo.append_job_event(
                    conn,
                    ns,
                    project_id=project_id,
                    job_id=job_id,
                    event_type="manual_retry_queued",
                    job_status="queued",
                    job_version=new_ver,
                    fencing_token=new_fence,
                    attempt_no=current["attempt_count"],
                    request_id=request_id,
                    correlation_id=current["correlation_id"],
                    operation_id=current["operation_id"],
                    actor_account_id=decision.principal.account_id,
                    reason_code="JOB_MANUAL_RETRY_QUEUED",
                    detail={"new_max_attempts": new_max, "reason": command.reason},
                )
                repo.insert_outbox(
                    conn,
                    ns,
                    project_id=project_id,
                    job_id=job_id,
                    job_kind=current["job_kind"],
                    queue_name=queue.ready_key,
                    available_at=now,
                )
                conn.execute(
                    text(
                        f"INSERT INTO {ns}.background_job_command_keys ("
                        "id, project_id, job_id, account_id, actor_id, action, "
                        "key_digest, fingerprint, event_id"
                        ") VALUES (:id, :p, :job, :acc, :actor, 'retry', :kd, :fp, :ev)"
                    ),
                    {
                        "id": uuid4(),
                        "p": project_id,
                        "job": job_id,
                        "acc": decision.principal.account_id,
                        "actor": decision.principal.actor_subject_id,
                        "kd": key_digest,
                        "fp": fingerprint,
                        "ev": ev_id,
                    },
                )
                job_row = dict(repo.find_job(conn, ns, project_id, job_id))
        self.flush_outbox(strict=False)
        return self._public_job(job_row, result_row=result_row, can_manage=True)

    def reclaim_expired(self, *, limit: int = 50) -> list[dict]:
        queue = self._require_queue()
        callbacks = {
            kind: spec.on_terminal_failure
            for kind, spec in self.kinds.items()
            if spec.on_terminal_failure is not None
        }
        with self.auth.transaction() as conn:
            ns = repo.ensure_jobs_schema(conn, self.schema)
            recovered = repo.reclaim_expired_leases(
                conn,
                ns,
                queue_name=queue.ready_key,
                limit=limit,
                on_terminal_failure_by_kind=callbacks,
            )
        if recovered:
            self.flush_outbox(strict=False)
        return recovered

    def claim_from_envelope(self, envelope: dict[str, str], *, worker_id: str) -> ClaimedJob | None:
        job_id = UUID(str(envelope["job_id"]))
        with self.auth.transaction() as conn:
            ns = repo.ensure_jobs_schema(conn, self.schema)
            return repo.claim_job(conn, ns, job_id=job_id, worker_id=worker_id)

    def _verify_worker_authority(self, claimed: ClaimedJob, *, service_token: str | None) -> None:
        refs = tuple(ResourceRef(item["kind"], UUID(item["id"])) for item in claimed.authority_refs)
        expected = {
            ResourceRef(item["kind"], UUID(item["id"])): int(
                claimed.expected_versions[f"{item['kind']}:{item['id']}"]
            )
            for item in claimed.authority_refs
            if f"{item['kind']}:{item['id']}" in claimed.expected_versions
        }
        if service_token is not None:
            with self.authorization.job_resources(
                service_token,
                claimed.initiator_account_id,
                claimed.project_id,
                claimed.required_action,
                refs,
                expected_versions=expected,
                request_id=claimed.request_id,
            ):
                return
        with self.auth.transaction() as conn:
            principal = self.authorization._principal(conn, claimed.initiator_account_id)
            project = self.authorization._project(conn, principal, claimed.project_id)
            inputs = self.authorization._lock_inputs(conn, principal, project)
            facts = self.authorization._facts(conn, refs, project.id, lock=False)
            now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
            for fact in facts:
                self.authorization._evaluate(
                    principal, project, fact, claimed.required_action, inputs, now
                )

    def execute_claimed(
        self,
        claimed: ClaimedJob,
        *,
        service_token: str | None = None,
    ) -> dict:
        queue = self._require_queue()
        spec = self.kinds.get(claimed.job_kind)
        if spec is None:
            with self.auth.transaction() as conn:
                ns = repo.ensure_jobs_schema(conn, self.schema)
                return repo.fail_attempt(
                    conn,
                    ns,
                    claimed=claimed,
                    error_code="JOB_HANDLER_UNAVAILABLE",
                    error_summary="registered_job_handler_missing",
                    retryable=False,
                    queue_name=queue.ready_key,
                )
        if spec.require_service_token and service_token is None:
            with self.auth.transaction() as conn:
                ns = repo.ensure_jobs_schema(conn, self.schema)
                return repo.fail_attempt(
                    conn,
                    ns,
                    claimed=claimed,
                    error_code="AUTH_SERVICE_INVALID",
                    error_summary="worker_service_token_required",
                    retryable=False,
                    queue_name=queue.ready_key,
                    on_terminal_failure=spec.on_terminal_failure,
                )
        try:
            self._verify_worker_authority(claimed, service_token=service_token)
        except AuthError as exc:
            with self.auth.transaction() as conn:
                ns = repo.ensure_jobs_schema(conn, self.schema)
                return repo.fail_attempt(
                    conn,
                    ns,
                    claimed=claimed,
                    error_code=exc.code,
                    error_summary="initiator_or_resource_authority_invalid",
                    retryable=False,
                    queue_name=queue.ready_key,
                    on_terminal_failure=spec.on_terminal_failure,
                )
        trace = TraceContext(
            request_id=claimed.request_id,
            correlation_id=claimed.correlation_id,
            operation_id=claimed.operation_id,
            run_id=claimed.run_id,
            attempt_id=claimed.attempt_id,
        )
        try:
            execution = run_traced(trace, lambda: spec.handler(claimed))
        except TerminalJobError as exc:
            with self.auth.transaction() as conn:
                ns = repo.ensure_jobs_schema(conn, self.schema)
                return repo.fail_attempt(
                    conn,
                    ns,
                    claimed=claimed,
                    error_code=exc.code,
                    error_summary=exc.summary,
                    retryable=False,
                    queue_name=queue.ready_key,
                    on_terminal_failure=spec.on_terminal_failure,
                )
        except AuthError as exc:
            with self.auth.transaction() as conn:
                ns = repo.ensure_jobs_schema(conn, self.schema)
                return repo.fail_attempt(
                    conn,
                    ns,
                    claimed=claimed,
                    error_code=exc.code,
                    error_summary="authorization_or_validation_rejected",
                    retryable=False,
                    queue_name=queue.ready_key,
                    on_terminal_failure=spec.on_terminal_failure,
                )
        except RetryableJobError as exc:
            with self.auth.transaction() as conn:
                ns = repo.ensure_jobs_schema(conn, self.schema)
                outcome = repo.fail_attempt(
                    conn,
                    ns,
                    claimed=claimed,
                    error_code=exc.code,
                    error_summary=exc.summary,
                    retryable=True,
                    queue_name=queue.ready_key,
                    on_terminal_failure=spec.on_terminal_failure,
                )
            self.flush_outbox(strict=False)
            return outcome
        except Exception:
            with self.auth.transaction() as conn:
                ns = repo.ensure_jobs_schema(conn, self.schema)
                outcome = repo.fail_attempt(
                    conn,
                    ns,
                    claimed=claimed,
                    error_code="JOB_EXECUTION_ERROR",
                    error_summary="unhandled_worker_execution_error",
                    retryable=True,
                    queue_name=queue.ready_key,
                    on_terminal_failure=spec.on_terminal_failure,
                )
            self.flush_outbox(strict=False)
            return outcome

        result_key = execution.result_key or f"{claimed.job_kind}:{claimed.job_id}"
        if service_token is not None:
            refs = tuple(
                ResourceRef(item["kind"], UUID(item["id"])) for item in claimed.authority_refs
            )
            expected = {
                ResourceRef(item["kind"], UUID(item["id"])): int(
                    claimed.expected_versions[f"{item['kind']}:{item['id']}"]
                )
                for item in claimed.authority_refs
                if f"{item['kind']}:{item['id']}" in claimed.expected_versions
            }
            try:
                with self.authorization.job_resources(
                    service_token,
                    claimed.initiator_account_id,
                    claimed.project_id,
                    claimed.required_action,
                    refs,
                    expected_versions=expected,
                    request_id=claimed.request_id,
                ):
                    pass
            except AuthError as exc:
                with self.auth.transaction() as conn:
                    ns = repo.ensure_jobs_schema(conn, self.schema)
                    return repo.fail_attempt(
                        conn,
                        ns,
                        claimed=claimed,
                        error_code=exc.code,
                        error_summary="authority_revoked_before_commit",
                        retryable=False,
                        queue_name=queue.ready_key,
                        on_terminal_failure=spec.on_terminal_failure,
                    )
        with self.auth.transaction() as conn:
            ns = repo.ensure_jobs_schema(conn, self.schema)
            return repo.complete_attempt(
                conn,
                ns,
                claimed=claimed,
                result_payload=execution.result_payload,
                result_key=result_key,
                result_summary=execution.result_summary,
                on_commit=execution.on_commit,
            )

    def handle_dispatch_envelope(
        self,
        envelope: dict[str, str],
        *,
        worker_id: str,
        service_token: str | None = None,
    ) -> dict:
        claimed = self.claim_from_envelope(envelope, worker_id=worker_id)
        if claimed is None:
            return {"processed": False, "outcome": "not_claimable", "job_id": envelope["job_id"]}
        outcome = self.execute_claimed(claimed, service_token=service_token)
        return {
            "processed": True,
            "job_id": str(claimed.job_id),
            "attempt_id": str(claimed.attempt_id),
            **outcome,
        }
