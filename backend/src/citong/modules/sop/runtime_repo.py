import json
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import text

from citong.modules.evidence.repository import _ns
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import row


def ensure_sop_runtime_schema(connection, schema: str) -> str:
    ns = _ns(schema)
    if (
        connection.execute(
            text("SELECT to_regclass(:t)"), {"t": f"{ns}.sop_instances"}
        ).scalar_one()
        is None
    ):
        raise AuthError("SOP_INSTANCE_UNAVAILABLE", 503)
    return ns


def find_instance(connection, ns: str, project_id: UUID, instance_id: UUID, *, lock: bool = False):
    sql = f"SELECT * FROM {ns}.sop_instances WHERE project_id=:p AND id=:id"
    if lock:
        sql += " FOR UPDATE"
    return row(connection, sql, {"p": project_id, "id": instance_id})


def find_instance_by_id(connection, ns: str, instance_id: UUID, *, lock: bool = False):
    sql = f"SELECT * FROM {ns}.sop_instances WHERE id=:id"
    if lock:
        sql += " FOR UPDATE"
    return row(connection, sql, {"id": instance_id})


def find_instance_by_operation(connection, ns: str, operation_id: UUID, *, lock: bool = False):
    sql = f"SELECT * FROM {ns}.sop_instances WHERE operation_id=:op"
    if lock:
        sql += " FOR UPDATE"
    return row(connection, sql, {"op": operation_id})


def find_instance_by_idempotency(
    connection,
    ns: str,
    *,
    project_id: UUID,
    account_id: UUID,
    template_id: UUID,
    subject_kind: str,
    subject_id: UUID,
    key_digest: str,
):
    return row(
        connection,
        f"SELECT * FROM {ns}.sop_instances "
        "WHERE project_id=:p AND created_by_account_id=:a AND template_id=:t "
        "AND subject_kind=:sk AND subject_id=:sid AND key_digest=:kd",
        {
            "p": project_id,
            "a": account_id,
            "t": template_id,
            "sk": subject_kind,
            "sid": subject_id,
            "kd": key_digest,
        },
    )


def find_step(
    connection,
    ns: str,
    project_id: UUID,
    instance_id: UUID,
    step_generation: int,
    *,
    lock: bool = False,
):
    sql = (
        f"SELECT * FROM {ns}.sop_instance_steps "
        "WHERE project_id=:p AND instance_id=:i AND step_generation=:g"
    )
    if lock:
        sql += " FOR UPDATE"
    return row(connection, sql, {"p": project_id, "i": instance_id, "g": step_generation})


def list_steps(connection, ns: str, project_id: UUID, instance_id: UUID):
    return (
        connection.execute(
            text(
                f"SELECT * FROM {ns}.sop_instance_steps "
                "WHERE project_id=:p AND instance_id=:i ORDER BY step_generation ASC"
            ),
            {"p": project_id, "i": instance_id},
        )
        .mappings()
        .all()
    )


def list_events(connection, ns: str, project_id: UUID, instance_id: UUID):
    return (
        connection.execute(
            text(
                f"SELECT * FROM {ns}.sop_instance_events "
                "WHERE project_id=:p AND instance_id=:i ORDER BY seq ASC"
            ),
            {"p": project_id, "i": instance_id},
        )
        .mappings()
        .all()
    )


def find_event_by_dedupe(connection, ns: str, project_id: UUID, instance_id: UUID, dedupe_key: str):
    return row(
        connection,
        f"SELECT * FROM {ns}.sop_instance_events "
        "WHERE project_id=:p AND instance_id=:i AND dedupe_key=:dk",
        {"p": project_id, "i": instance_id, "dk": dedupe_key},
    )


def insert_step(
    connection,
    ns: str,
    *,
    project_id: UUID,
    instance_id: UUID,
    step_generation: int,
    step_id: str,
    step_kind: str,
    step_owner: str,
    status: str,
    required_evidence: list[str],
    deadline_hours: int | None = None,
    check_job_id: UUID | None = None,
    evidence_refs: list[dict] | None = None,
    assignee_account_id: UUID | None = None,
    decision_outcome: str | None = None,
    decision_reason: str | None = None,
    actor_account_id: UUID | None = None,
    completed: bool = False,
) -> UUID:
    sid = uuid4()
    now = connection.execute(text("SELECT clock_timestamp()")).scalar_one()
    deadline_at = now + timedelta(hours=deadline_hours) if deadline_hours is not None else None
    connection.execute(
        text(
            f"INSERT INTO {ns}.sop_instance_steps ("
            "id, project_id, instance_id, step_generation, step_id, step_kind, step_owner, "
            "status, check_job_id, required_evidence, evidence_refs, assignee_account_id, "
            "human_token, deadline_at, decision_outcome, decision_reason, actor_account_id, "
            "entered_at, completed_at"
            ") VALUES ("
            ":id, :p, :inst, :gen, :sid, :skind, :sowner, "
            ":st, :jid, :req, CAST(:evrefs AS jsonb), :ass, 1, :dl, :dout, :dres, :actor, "
            ":now, :cat"
            ")"
        ),
        {
            "id": sid,
            "p": project_id,
            "inst": instance_id,
            "gen": step_generation,
            "sid": step_id,
            "skind": step_kind,
            "sowner": step_owner,
            "st": status,
            "jid": check_job_id,
            "req": list(required_evidence),
            "evrefs": json.dumps(evidence_refs or [], ensure_ascii=False),
            "ass": assignee_account_id,
            "dl": deadline_at,
            "dout": decision_outcome,
            "dres": decision_reason,
            "actor": actor_account_id,
            "now": now,
            "cat": now if completed else None,
        },
    )
    return sid


def append_event(
    connection,
    ns: str,
    *,
    project_id: UUID,
    instance_id: UUID,
    step_generation: int,
    from_status: str | None,
    to_status: str,
    event_type: str,
    step_id: str,
    actor_account_id: UUID | None,
    job_id: UUID | None,
    key_digest: str,
    fingerprint: str,
    dedupe_key: str | None,
    request_id: UUID,
    detail: dict | None = None,
) -> UUID:
    ev_id = uuid4()
    connection.execute(
        text(
            f"INSERT INTO {ns}.sop_instance_events ("
            "id, project_id, instance_id, step_generation, from_status, to_status, "
            "event_type, step_id, actor_account_id, job_id, key_digest, fingerprint, "
            "dedupe_key, request_id, detail"
            ") VALUES ("
            ":id, :p, :inst, :gen, :fst, :tst, :etype, :sid, :actor, :jid, :kd, :fp, :dk, :req, CAST(:det AS jsonb)"
            ")"
        ),
        {
            "id": ev_id,
            "p": project_id,
            "inst": instance_id,
            "gen": step_generation,
            "fst": from_status,
            "tst": to_status,
            "etype": event_type,
            "sid": step_id,
            "actor": actor_account_id,
            "jid": job_id,
            "kd": key_digest,
            "fp": fingerprint,
            "dk": dedupe_key,
            "req": request_id,
            "det": json.dumps(detail or {}, ensure_ascii=False),
        },
    )
    return ev_id


def ensure_human_nodes_schema(connection, schema: str) -> str:
    ns = _ns(schema)
    if (
        connection.execute(
            text("SELECT to_regclass(:t)"), {"t": f"{ns}.sop_human_decisions"}
        ).scalar_one()
        is None
    ):
        raise AuthError("SOP_INSTANCE_UNAVAILABLE", 503)
    return ns


def insert_human_decision(
    connection,
    ns: str,
    *,
    project_id: UUID,
    instance_id: UUID,
    step_generation: int,
    step_id: str,
    human_token: int,
    action: str,
    decision_outcome: str | None,
    opinion: str,
    reason: str,
    evidence_refs: list[dict],
    assignee_account_id: UUID | None,
    actor_account_id: UUID,
    actor_subject_id: UUID,
    authorization_input_ids: list[UUID],
    authoritative_event_id: UUID,
) -> dict:
    did = uuid4()
    return dict(
        connection.execute(
            text(
                f"INSERT INTO {ns}.sop_human_decisions ("
                "id, project_id, instance_id, step_generation, step_id, human_token, "
                "action, decision_outcome, opinion, reason, evidence_refs, "
                "assignee_account_id, actor_account_id, actor_subject_id, "
                "authorization_input_ids, authoritative_event_id"
                ") VALUES ("
                ":id, :p, :inst, :gen, :sid, :htok, :act, :dout, :op, :res, CAST(:evrefs AS jsonb), "
                ":ass, :actor, :asub, :authins, :evid"
                ") RETURNING *"
            ),
            {
                "id": did,
                "p": project_id,
                "inst": instance_id,
                "gen": step_generation,
                "sid": step_id,
                "htok": human_token,
                "act": action,
                "dout": decision_outcome,
                "op": opinion,
                "res": reason,
                "evrefs": json.dumps(evidence_refs, ensure_ascii=False),
                "ass": assignee_account_id,
                "actor": actor_account_id,
                "asub": actor_subject_id,
                "authins": list(authorization_input_ids),
                "evid": authoritative_event_id,
            },
        )
        .mappings()
        .one()
    )


def list_human_decisions(connection, ns: str, project_id: UUID, instance_id: UUID):
    return (
        connection.execute(
            text(
                f"SELECT * FROM {ns}.sop_human_decisions "
                "WHERE project_id=:p AND instance_id=:inst "
                "ORDER BY occurred_at ASC, id ASC"
            ),
            {"p": project_id, "inst": instance_id},
        )
        .mappings()
        .all()
    )


def has_human_decision_for_token(
    connection, ns: str, project_id: UUID, instance_id: UUID, human_token: int
) -> bool:
    found = connection.execute(
        text(
            f"SELECT 1 FROM {ns}.sop_human_decisions "
            "WHERE project_id=:p AND instance_id=:inst AND human_token=:htok "
            "AND action IN ('human_sign', 'human_escalate', 'human_pause') "
            "LIMIT 1"
        ),
        {"p": project_id, "inst": instance_id, "htok": human_token},
    ).scalar_one_or_none()
    return found is not None


def list_human_todos(
    connection,
    ns: str,
    project_id: UUID,
    *,
    limit: int = 50,
    assignee_account_id: UUID | None = None,
    overdue_only: bool = False,
):
    clauses = [
        "i.project_id=:p",
        "(i.status = 'waiting_human' OR (i.status = 'paused' AND s.step_kind = 'expert_review'))",
    ]
    params: dict = {"p": project_id, "lim": limit}
    if assignee_account_id is not None:
        clauses.append("s.assignee_account_id=:ass")
        params["ass"] = assignee_account_id
    if overdue_only:
        clauses.append("s.deadline_at IS NOT NULL AND s.deadline_at < clock_timestamp()")
    where = " AND ".join(clauses)
    return (
        connection.execute(
            text(
                f"SELECT i.id AS instance_id, i.project_id, i.template_id, i.template_revision, "
                "i.subject_kind, i.subject_id, i.status, i.current_step_id, i.step_generation, "
                "i.version, i.updated_at, s.human_token, s.assignee_account_id, s.deadline_at, "
                "(s.deadline_at IS NOT NULL AND s.deadline_at < clock_timestamp()) AS overdue, "
                "s.required_evidence, s.evidence_refs, "
                f"(SELECT count(*) FROM {ns}.sop_human_decisions d "
                "WHERE d.project_id=i.project_id AND d.instance_id=i.id "
                "AND d.step_generation=i.step_generation) AS decision_count "
                f"FROM {ns}.sop_instances i "
                f"JOIN {ns}.sop_instance_steps s "
                "ON s.project_id=i.project_id AND s.instance_id=i.id AND s.step_generation=i.step_generation "
                f"WHERE {where} "
                "ORDER BY s.deadline_at ASC NULLS LAST, i.updated_at DESC, i.id DESC "
                "LIMIT :lim"
            ),
            params,
        )
        .mappings()
        .all()
    )
