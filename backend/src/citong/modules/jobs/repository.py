import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from citong.modules.assets.commands import canonical
from citong.modules.evidence.repository import _ns
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row
from citong.modules.jobs.models import ClaimedJob, RetryPolicy
from citong.modules.jobs.queue import build_envelope


def ensure_jobs_schema(connection, schema: str) -> str:
    ns = _ns(schema)
    if (
        connection.execute(
            text("SELECT to_regclass(:t)"), {"t": f"{ns}.background_jobs"}
        ).scalar_one()
        is None
    ):
        raise AuthError("JOB_UNAVAILABLE", 503)
    return ns


def find_job(connection, ns: str, project_id: UUID, job_id: UUID, *, lock: bool = False):
    sql = f"SELECT * FROM {ns}.background_jobs WHERE project_id=:p AND id=:id"
    if lock:
        sql += " FOR UPDATE"
    return row(connection, sql, {"p": project_id, "id": job_id})


def find_job_by_id(connection, ns: str, job_id: UUID, *, lock: bool = False):
    sql = f"SELECT * FROM {ns}.background_jobs WHERE id=:id"
    if lock:
        sql += " FOR UPDATE"
    return row(connection, sql, {"id": job_id})


def find_job_by_operation(connection, ns: str, operation_id: UUID, *, lock: bool = False):
    sql = f"SELECT * FROM {ns}.background_jobs WHERE operation_id=:op"
    if lock:
        sql += " FOR UPDATE"
    return row(connection, sql, {"op": operation_id})


def find_job_by_idempotency(
    connection,
    ns: str,
    *,
    project_id: UUID,
    initiator_account_id: UUID,
    job_kind: str,
    target_kind: str,
    target_id: UUID,
    key_digest: str,
):
    return row(
        connection,
        f"SELECT * FROM {ns}.background_jobs "
        "WHERE project_id=:p AND initiator_account_id=:a AND job_kind=:kind "
        "AND target_kind=:tk AND target_id=:tid AND idempotency_key_digest=:kd",
        {
            "p": project_id,
            "a": initiator_account_id,
            "kind": job_kind,
            "tk": target_kind,
            "tid": target_id,
            "kd": key_digest,
        },
    )


def find_job_result(connection, ns: str, job_id: UUID):
    return row(
        connection,
        f"SELECT * FROM {ns}.background_job_results WHERE job_id=:id",
        {"id": job_id},
    )


def list_job_events(connection, ns: str, project_id: UUID, job_id: UUID):
    return (
        connection.execute(
            text(
                f"SELECT * FROM {ns}.background_job_events "
                "WHERE project_id=:p AND job_id=:id ORDER BY seq ASC"
            ),
            {"p": project_id, "id": job_id},
        )
        .mappings()
        .all()
    )


def list_job_attempts(connection, ns: str, project_id: UUID, job_id: UUID):
    return (
        connection.execute(
            text(
                f"SELECT * FROM {ns}.background_job_attempts "
                "WHERE project_id=:p AND job_id=:id ORDER BY attempt_no ASC"
            ),
            {"p": project_id, "id": job_id},
        )
        .mappings()
        .all()
    )


def append_job_event(
    connection,
    ns: str,
    *,
    project_id: UUID,
    job_id: UUID,
    event_type: str,
    job_status: str,
    job_version: int,
    fencing_token: int,
    attempt_no: int,
    request_id: UUID,
    correlation_id: UUID,
    operation_id: UUID,
    run_id: UUID | None = None,
    attempt_id: UUID | None = None,
    actor_account_id: UUID | None = None,
    reason_code: str | None = None,
    detail: dict | None = None,
) -> UUID:
    event_id = uuid4()
    connection.execute(
        text(
            f"INSERT INTO {ns}.background_job_events ("
            "id, project_id, job_id, event_type, job_status, job_version, fencing_token, "
            "attempt_no, run_id, attempt_id, request_id, correlation_id, operation_id, "
            "actor_account_id, reason_code, detail"
            ") VALUES ("
            ":id, :p, :job, :etype, :jstatus, :jver, :fence, :attno, :run, :att, "
            ":req, :corr, :op, :actor, :rcode, CAST(:detail AS jsonb)"
            ")"
        ),
        {
            "id": event_id,
            "p": project_id,
            "job": job_id,
            "etype": event_type,
            "jstatus": job_status,
            "jver": job_version,
            "fence": fencing_token,
            "attno": attempt_no,
            "run": run_id,
            "att": attempt_id,
            "req": request_id,
            "corr": correlation_id,
            "op": operation_id,
            "actor": actor_account_id,
            "rcode": reason_code,
            "detail": json.dumps(detail or {}, ensure_ascii=False),
        },
    )
    return event_id


def insert_outbox(
    connection,
    ns: str,
    *,
    project_id: UUID,
    job_id: UUID,
    job_kind: str,
    queue_name: str,
    available_at: datetime,
) -> UUID:
    outbox_id = uuid4()
    envelope = build_envelope(
        job_id=job_id,
        project_id=project_id,
        job_kind=job_kind,
        available_at=available_at,
        enqueue_id=outbox_id,
    )
    connection.execute(
        text(
            f"INSERT INTO {ns}.background_job_outbox ("
            "id, project_id, job_id, queue_name, envelope, available_at"
            ") VALUES ("
            ":id, :p, :job, :qname, CAST(:env AS jsonb), :avail"
            ")"
        ),
        {
            "id": outbox_id,
            "p": project_id,
            "job": job_id,
            "qname": queue_name,
            "env": json.dumps(envelope, sort_keys=True, separators=(",", ":")),
            "avail": available_at,
        },
    )
    return outbox_id


def create_job_with_outbox(
    connection,
    ns: str,
    *,
    project_id: UUID,
    operation_id: UUID,
    job_kind: str,
    required_action: str,
    target_kind: str,
    target_id: UUID,
    authority_refs: list[dict[str, str]],
    expected_versions: dict[str, int],
    initiator_account_id: UUID,
    initiator_actor_id: UUID,
    initiator_membership_id: UUID,
    authorization_version: int,
    authorization_input_ids: list[UUID],
    idempotency_scope_digest: str,
    idempotency_key_id: str,
    idempotency_key_digest: str,
    input_snapshot: dict,
    input_digest: str,
    retry_policy: RetryPolicy,
    request_id: UUID,
    correlation_id: UUID,
    queue_name: str,
    reason: str,
) -> dict:
    job_id = uuid4()
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    connection.execute(
        text(
            f"INSERT INTO {ns}.background_jobs ("
            "id, project_id, operation_id, job_kind, required_action, target_kind, target_id, "
            "authority_refs, expected_versions, initiator_account_id, initiator_actor_id, "
            "initiator_membership_id, authorization_version, authorization_input_ids, "
            "idempotency_scope_digest, idempotency_key_id, idempotency_key_digest, "
            "input_snapshot, input_digest, canonicalization_version, retry_policy, status, "
            "version, fencing_token, cancel_generation, attempt_count, max_attempts, "
            "available_at, request_id, correlation_id, created_at, updated_at"
            ") VALUES ("
            ":id, :p, :op, :kind, :action, :tkind, :tid, "
            "CAST(:arefs AS jsonb), CAST(:evers AS jsonb), :acc, :actor, :mem, :authv, :authins, "
            ":sdig, :kid, :kdig, CAST(:snap AS jsonb), :idig, 'T050-v1', CAST(:rpol AS jsonb), 'queued', "
            "1, 1, 0, 0, :max_att, :avail, :req, :corr, :now, :now"
            ")"
        ),
        {
            "id": job_id,
            "p": project_id,
            "op": operation_id,
            "kind": job_kind,
            "action": required_action,
            "tkind": target_kind,
            "tid": target_id,
            "arefs": json.dumps(authority_refs, ensure_ascii=False),
            "evers": json.dumps(expected_versions, ensure_ascii=False),
            "acc": initiator_account_id,
            "actor": initiator_actor_id,
            "mem": initiator_membership_id,
            "authv": authorization_version,
            "authins": authorization_input_ids,
            "sdig": idempotency_scope_digest,
            "kid": idempotency_key_id,
            "kdig": idempotency_key_digest,
            "snap": json.dumps(input_snapshot, ensure_ascii=False),
            "idig": input_digest,
            "rpol": retry_policy.model_dump_json(),
            "max_att": retry_policy.max_attempts,
            "avail": now,
            "req": request_id,
            "corr": correlation_id,
            "now": now,
        },
    )
    append_job_event(
        connection,
        ns,
        project_id=project_id,
        job_id=job_id,
        event_type="queued",
        job_status="queued",
        job_version=1,
        fencing_token=1,
        attempt_no=0,
        request_id=request_id,
        correlation_id=correlation_id,
        operation_id=operation_id,
        actor_account_id=initiator_account_id,
        reason_code="JOB_QUEUED",
        detail={"job_kind": job_kind, "reason": reason, "max_attempts": retry_policy.max_attempts},
    )
    insert_outbox(
        connection,
        ns,
        project_id=project_id,
        job_id=job_id,
        job_kind=job_kind,
        queue_name=queue_name,
        available_at=now,
    )
    return find_job(connection, ns, project_id, job_id)


def claim_job(
    connection,
    ns: str,
    *,
    job_id: UUID,
    worker_id: str,
) -> ClaimedJob | None:
    current = find_job_by_id(connection, ns, job_id, lock=True)
    if current is None:
        return None
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    if current["status"] != "queued":
        return None
    if current["available_at"] > now:
        return None
    if current["attempt_count"] >= current["max_attempts"]:
        return None
    policy = RetryPolicy.model_validate(current["retry_policy"])
    attempt_no = current["attempt_count"] + 1
    new_version = current["version"] + 1
    new_fence = current["fencing_token"] + 1
    lease_id = uuid4()
    lease_until = now + timedelta(seconds=policy.lease_seconds)
    run_id = uuid4()
    attempt_id = uuid4()
    connection.execute(
        text(
            f"UPDATE {ns}.background_jobs SET "
            "status='running', version=:ver, fencing_token=:fence, "
            "attempt_count=:attno, lease_id=:lid, lease_until=:luntil, "
            "claimed_by_worker=:worker, last_run_id=:run, last_attempt_id=:attid, "
            "started_at=COALESCE(started_at, :now), updated_at=:now "
            "WHERE id=:id"
        ),
        {
            "ver": new_version,
            "fence": new_fence,
            "attno": attempt_no,
            "lid": lease_id,
            "luntil": lease_until,
            "worker": worker_id,
            "run": run_id,
            "attid": attempt_id,
            "now": now,
            "id": job_id,
        },
    )
    connection.execute(
        text(
            f"INSERT INTO {ns}.background_job_attempts ("
            "id, project_id, job_id, attempt_no, run_id, fencing_token, cancel_generation, "
            "lease_id, lease_until, worker_id, request_id, correlation_id, operation_id, "
            "status, started_at"
            ") VALUES ("
            ":id, :p, :job, :attno, :run, :fence, :cgen, "
            ":lid, :luntil, :worker, :req, :corr, :op, 'running', :now"
            ")"
        ),
        {
            "id": attempt_id,
            "p": current["project_id"],
            "job": job_id,
            "attno": attempt_no,
            "run": run_id,
            "fence": new_fence,
            "cgen": current["cancel_generation"],
            "lid": lease_id,
            "luntil": lease_until,
            "worker": worker_id,
            "req": current["request_id"],
            "corr": current["correlation_id"],
            "op": current["operation_id"],
            "now": now,
        },
    )
    append_job_event(
        connection,
        ns,
        project_id=current["project_id"],
        job_id=job_id,
        event_type="running",
        job_status="running",
        job_version=new_version,
        fencing_token=new_fence,
        attempt_no=attempt_no,
        run_id=run_id,
        attempt_id=attempt_id,
        request_id=current["request_id"],
        correlation_id=current["correlation_id"],
        operation_id=current["operation_id"],
        reason_code="WORKER_CLAIMED",
        detail={"worker_id": worker_id, "lease_id": str(lease_id)},
    )
    return ClaimedJob(
        job_id=job_id,
        project_id=current["project_id"],
        operation_id=current["operation_id"],
        job_kind=current["job_kind"],
        required_action=current["required_action"],
        target_kind=current["target_kind"],
        target_id=current["target_id"],
        authority_refs=tuple(current["authority_refs"]),
        expected_versions=dict(current["expected_versions"]),
        initiator_account_id=current["initiator_account_id"],
        input_snapshot=dict(current["input_snapshot"]),
        version=new_version,
        fencing_token=new_fence,
        cancel_generation=current["cancel_generation"],
        attempt_count=attempt_no,
        max_attempts=current["max_attempts"],
        attempt_id=attempt_id,
        run_id=run_id,
        lease_id=lease_id,
        lease_until=lease_until,
        request_id=current["request_id"],
        correlation_id=current["correlation_id"],
    )


def _record_stale_attempt(
    connection,
    ns: str,
    *,
    current: dict,
    claimed: ClaimedJob,
    reason_code: str,
) -> dict:
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    connection.execute(
        text(
            f"UPDATE {ns}.background_job_attempts SET "
            "status='stale_rejected', error_code=:code, finished_at=:now "
            "WHERE id=:att AND status='running'"
        ),
        {"code": reason_code, "now": now, "att": claimed.attempt_id},
    )
    append_job_event(
        connection,
        ns,
        project_id=current["project_id"],
        job_id=current["id"],
        event_type="stale_rejected",
        job_status=current["status"],
        job_version=current["version"],
        fencing_token=current["fencing_token"],
        attempt_no=claimed.attempt_count,
        run_id=claimed.run_id,
        attempt_id=claimed.attempt_id,
        request_id=current["request_id"],
        correlation_id=current["correlation_id"],
        operation_id=current["operation_id"],
        reason_code=reason_code,
        detail={
            "stale_fencing_token": claimed.fencing_token,
            "current_fencing_token": current["fencing_token"],
            "current_status": current["status"],
        },
    )
    return {
        "committed": False,
        "outcome": "stale_rejected",
        "job_status": current["status"],
        "fencing_token": current["fencing_token"],
    }


def complete_attempt(
    connection,
    ns: str,
    *,
    claimed: ClaimedJob,
    result_payload: dict,
    result_key: str,
    result_summary: dict | None,
    on_commit=None,
) -> dict:
    lock_domain(connection, claimed.project_id)
    current = find_job_by_id(connection, ns, claimed.job_id, lock=True)
    if current is None:
        return {"committed": False, "outcome": "missing"}
    if (
        current["status"] != "running"
        or current["fencing_token"] != claimed.fencing_token
        or current["lease_id"] != claimed.lease_id
        or current["cancel_generation"] != claimed.cancel_generation
    ):
        return _record_stale_attempt(
            connection,
            ns,
            current=current,
            claimed=claimed,
            reason_code="JOB_FENCING_CONFLICT",
        )
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    new_version = current["version"] + 1
    result_digest = __import__("hashlib").sha256(canonical(result_payload)).hexdigest()
    if on_commit is not None:
        on_commit(connection, dict(current))
    try:
        connection.execute(
            text(
                f"INSERT INTO {ns}.background_job_results ("
                "job_id, project_id, operation_id, attempt_id, fencing_token, "
                "result_key, result_digest, result_payload, created_at"
                ") VALUES ("
                ":job, :p, :op, :att, :fence, :rkey, :rdig, CAST(:rpay AS jsonb), :now"
                ")"
            ),
            {
                "job": claimed.job_id,
                "p": claimed.project_id,
                "op": claimed.operation_id,
                "att": claimed.attempt_id,
                "fence": claimed.fencing_token,
                "rkey": result_key,
                "rdig": result_digest,
                "rpay": json.dumps(result_payload, ensure_ascii=False),
                "now": now,
            },
        )
    except IntegrityError as exc:
        raise AuthError("JOB_IDEMPOTENCY_CONFLICT", 409) from exc
    connection.execute(
        text(
            f"UPDATE {ns}.background_job_attempts SET "
            "status='succeeded', finished_at=:now WHERE id=:att AND status='running'"
        ),
        {"now": now, "att": claimed.attempt_id},
    )
    summary = result_summary if result_summary is not None else result_payload
    connection.execute(
        text(
            f"UPDATE {ns}.background_jobs SET "
            "status='succeeded', version=:ver, lease_id=NULL, lease_until=NULL, "
            "claimed_by_worker=NULL, last_error_code=NULL, last_error_summary=NULL, "
            "result_summary=CAST(:rsum AS jsonb), completed_at=:now, updated_at=:now "
            "WHERE id=:job"
        ),
        {
            "ver": new_version,
            "rsum": json.dumps(summary, ensure_ascii=False),
            "now": now,
            "job": claimed.job_id,
        },
    )
    append_job_event(
        connection,
        ns,
        project_id=claimed.project_id,
        job_id=claimed.job_id,
        event_type="succeeded",
        job_status="succeeded",
        job_version=new_version,
        fencing_token=claimed.fencing_token,
        attempt_no=claimed.attempt_count,
        run_id=claimed.run_id,
        attempt_id=claimed.attempt_id,
        request_id=claimed.request_id,
        correlation_id=claimed.correlation_id,
        operation_id=claimed.operation_id,
        reason_code="JOB_SUCCEEDED",
        detail={"result_key": result_key, "result_digest": result_digest},
    )
    return {
        "committed": True,
        "outcome": "succeeded",
        "job_status": "succeeded",
        "job_version": new_version,
        "result_digest": result_digest,
    }


def fail_attempt(
    connection,
    ns: str,
    *,
    claimed: ClaimedJob,
    error_code: str,
    error_summary: str,
    retryable: bool,
    queue_name: str,
    on_terminal_failure=None,
) -> dict:
    lock_domain(connection, claimed.project_id)
    current = find_job_by_id(connection, ns, claimed.job_id, lock=True)
    if current is None:
        return {"committed": False, "outcome": "missing"}
    if (
        current["status"] != "running"
        or current["fencing_token"] != claimed.fencing_token
        or current["lease_id"] != claimed.lease_id
        or current["cancel_generation"] != claimed.cancel_generation
    ):
        return _record_stale_attempt(
            connection,
            ns,
            current=current,
            claimed=claimed,
            reason_code="JOB_FENCING_CONFLICT",
        )
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    new_version = current["version"] + 1
    new_fence = current["fencing_token"] + 1
    connection.execute(
        text(
            f"UPDATE {ns}.background_job_attempts SET "
            "status='failed', error_code=:code, finished_at=:now "
            "WHERE id=:att AND status='running'"
        ),
        {"code": error_code, "now": now, "att": claimed.attempt_id},
    )
    can_retry = retryable and current["attempt_count"] < current["max_attempts"]
    if can_retry:
        policy = RetryPolicy.model_validate(current["retry_policy"])
        delay_ms = policy.delay_ms_for_attempt(claimed.attempt_count)
        next_at = now + timedelta(milliseconds=delay_ms)
        connection.execute(
            text(
                f"UPDATE {ns}.background_jobs SET "
                "status='queued', version=:ver, fencing_token=:fence, "
                "lease_id=NULL, lease_until=NULL, claimed_by_worker=NULL, "
                "available_at=:avail, last_error_code=:code, last_error_summary=:sum, "
                "updated_at=:now WHERE id=:job"
            ),
            {
                "ver": new_version,
                "fence": new_fence,
                "avail": next_at,
                "code": error_code,
                "sum": error_summary,
                "now": now,
                "job": claimed.job_id,
            },
        )
        append_job_event(
            connection,
            ns,
            project_id=claimed.project_id,
            job_id=claimed.job_id,
            event_type="retry_scheduled",
            job_status="queued",
            job_version=new_version,
            fencing_token=new_fence,
            attempt_no=claimed.attempt_count,
            run_id=claimed.run_id,
            attempt_id=claimed.attempt_id,
            request_id=claimed.request_id,
            correlation_id=claimed.correlation_id,
            operation_id=claimed.operation_id,
            reason_code=error_code,
            detail={
                "retry_delay_ms": delay_ms,
                "attempt_count": current["attempt_count"],
                "max_attempts": current["max_attempts"],
            },
        )
        insert_outbox(
            connection,
            ns,
            project_id=claimed.project_id,
            job_id=claimed.job_id,
            job_kind=claimed.job_kind,
            queue_name=queue_name,
            available_at=next_at,
        )
        return {
            "committed": True,
            "outcome": "retry_scheduled",
            "job_status": "queued",
            "job_version": new_version,
            "available_at": next_at.astimezone(UTC).isoformat(),
        }
    final_code = (
        "JOB_ATTEMPTS_EXHAUSTED"
        if retryable and current["attempt_count"] >= current["max_attempts"]
        else error_code
    )
    if on_terminal_failure is not None:
        on_terminal_failure(connection, dict(current), final_code)
    connection.execute(
        text(
            f"UPDATE {ns}.background_jobs SET "
            "status='failed', version=:ver, fencing_token=:fence, "
            "lease_id=NULL, lease_until=NULL, claimed_by_worker=NULL, "
            "last_error_code=:code, last_error_summary=:sum, "
            "failed_at=:now, updated_at=:now WHERE id=:job"
        ),
        {
            "ver": new_version,
            "fence": new_fence,
            "code": final_code,
            "sum": error_summary,
            "now": now,
            "job": claimed.job_id,
        },
    )
    append_job_event(
        connection,
        ns,
        project_id=claimed.project_id,
        job_id=claimed.job_id,
        event_type="failed",
        job_status="failed",
        job_version=new_version,
        fencing_token=new_fence,
        attempt_no=claimed.attempt_count,
        run_id=claimed.run_id,
        attempt_id=claimed.attempt_id,
        request_id=claimed.request_id,
        correlation_id=claimed.correlation_id,
        operation_id=claimed.operation_id,
        reason_code=final_code,
        detail={
            "last_error_code": error_code,
            "attempt_count": current["attempt_count"],
            "max_attempts": current["max_attempts"],
        },
    )
    return {
        "committed": True,
        "outcome": "failed",
        "job_status": "failed",
        "job_version": new_version,
        "error_code": final_code,
    }


def reclaim_expired_leases(
    connection,
    ns: str,
    *,
    queue_name: str,
    limit: int = 50,
    on_terminal_failure_by_kind: dict | None = None,
) -> list[dict]:
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    candidates = (
        connection.execute(
            text(
                f"SELECT id, project_id FROM {ns}.background_jobs "
                "WHERE status='running' AND lease_until <= :now "
                "ORDER BY project_id ASC, lease_until ASC LIMIT :lim"
            ),
            {"now": now, "lim": limit},
        )
        .mappings()
        .all()
    )
    recovered = []
    locked_projects: set[UUID] = set()
    for cand in candidates:
        proj_id = cand["project_id"]
        if proj_id not in locked_projects:
            lock_domain(connection, proj_id)
            locked_projects.add(proj_id)
        job_id = cand["id"]
        current = find_job_by_id(connection, ns, job_id, lock=True)
        if current is None or current["status"] != "running" or current["lease_until"] > now:
            continue
        new_version = current["version"] + 1
        new_fence = current["fencing_token"] + 1
        if current["last_attempt_id"]:
            connection.execute(
                text(
                    f"UPDATE {ns}.background_job_attempts SET "
                    "status='abandoned', error_code='WORKER_LEASE_EXPIRED', finished_at=:now "
                    "WHERE id=:att AND status='running'"
                ),
                {"now": now, "att": current["last_attempt_id"]},
            )
        if current["attempt_count"] < current["max_attempts"]:
            connection.execute(
                text(
                    f"UPDATE {ns}.background_jobs SET "
                    "status='queued', version=:ver, fencing_token=:fence, "
                    "lease_id=NULL, lease_until=NULL, claimed_by_worker=NULL, "
                    "available_at=:now, last_error_code='WORKER_LEASE_EXPIRED', "
                    "last_error_summary='worker_lease_expired_reclaimed', updated_at=:now "
                    "WHERE id=:id"
                ),
                {"ver": new_version, "fence": new_fence, "now": now, "id": job_id},
            )
            append_job_event(
                connection,
                ns,
                project_id=current["project_id"],
                job_id=job_id,
                event_type="lease_expired",
                job_status="queued",
                job_version=new_version,
                fencing_token=new_fence,
                attempt_no=current["attempt_count"],
                run_id=current["last_run_id"],
                attempt_id=current["last_attempt_id"],
                request_id=current["request_id"],
                correlation_id=current["correlation_id"],
                operation_id=current["operation_id"],
                reason_code="WORKER_LEASE_EXPIRED",
                detail={"requeued": True, "attempt_count": current["attempt_count"]},
            )
            insert_outbox(
                connection,
                ns,
                project_id=current["project_id"],
                job_id=job_id,
                job_kind=current["job_kind"],
                queue_name=queue_name,
                available_at=now,
            )
            recovered.append(
                {
                    "job_id": str(job_id),
                    "outcome": "requeued",
                    "version": new_version,
                    "fencing_token": new_fence,
                }
            )
        else:
            callback = (on_terminal_failure_by_kind or {}).get(current["job_kind"])
            if callback is not None:
                callback(connection, dict(current), "JOB_ATTEMPTS_EXHAUSTED")
            connection.execute(
                text(
                    f"UPDATE {ns}.background_jobs SET "
                    "status='failed', version=:ver, fencing_token=:fence, "
                    "lease_id=NULL, lease_until=NULL, claimed_by_worker=NULL, "
                    "last_error_code='JOB_ATTEMPTS_EXHAUSTED', "
                    "last_error_summary='worker_lease_expired_attempts_exhausted', "
                    "failed_at=:now, updated_at=:now WHERE id=:id"
                ),
                {"ver": new_version, "fence": new_fence, "now": now, "id": job_id},
            )
            append_job_event(
                connection,
                ns,
                project_id=current["project_id"],
                job_id=job_id,
                event_type="lease_expired",
                job_status="failed",
                job_version=new_version,
                fencing_token=new_fence,
                attempt_no=current["attempt_count"],
                run_id=current["last_run_id"],
                attempt_id=current["last_attempt_id"],
                request_id=current["request_id"],
                correlation_id=current["correlation_id"],
                operation_id=current["operation_id"],
                reason_code="WORKER_LEASE_EXPIRED",
                detail={"requeued": False, "attempt_count": current["attempt_count"]},
            )
            append_job_event(
                connection,
                ns,
                project_id=current["project_id"],
                job_id=job_id,
                event_type="failed",
                job_status="failed",
                job_version=new_version,
                fencing_token=new_fence,
                attempt_no=current["attempt_count"],
                run_id=current["last_run_id"],
                attempt_id=current["last_attempt_id"],
                request_id=current["request_id"],
                correlation_id=current["correlation_id"],
                operation_id=current["operation_id"],
                reason_code="JOB_ATTEMPTS_EXHAUSTED",
                detail={"cause": "WORKER_LEASE_EXPIRED"},
            )
            recovered.append(
                {
                    "job_id": str(job_id),
                    "outcome": "failed",
                    "version": new_version,
                    "fencing_token": new_fence,
                }
            )
    return recovered
