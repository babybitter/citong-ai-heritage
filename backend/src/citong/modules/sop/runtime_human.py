import hashlib
import json
from datetime import UTC
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from citong.api.contracts import VersionString
from citong.modules.assets.commands import canonical
from citong.modules.authorization.models import ResourceFacts, ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.identity.models import ProjectRole
from citong.modules.sop import runtime_repo as repo
from citong.modules.sop.definition import Note, next_step, rule_trace

HumanOutcome = Literal["confirmed", "supplement", "escalate"]


class HumanCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HumanEvidenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_kind: Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[a-z][a-z0-9_]*$")]
    ref_id: UUID
    ref_version: VersionString | None = None
    summary: Annotated[str | None, Field(max_length=256)] = None


class HumanReassignCommand(HumanCommand):
    expected_version: VersionString
    expected_human_token: VersionString
    target_assignee_account_id: UUID
    opinion: Note
    reason: Note


class HumanPauseCommand(HumanCommand):
    expected_version: VersionString
    expected_human_token: VersionString
    opinion: Note
    reason: Note


class HumanSupplementCommand(HumanCommand):
    expected_version: VersionString
    expected_human_token: VersionString
    evidence_refs: Annotated[list[HumanEvidenceInput], Field(min_length=1, max_length=32)]
    opinion: Note
    reason: Note


class HumanSignCommand(HumanCommand):
    expected_version: VersionString
    expected_human_token: VersionString
    decision_outcome: HumanOutcome
    opinion: Note
    evidence_refs: list[HumanEvidenceInput] = Field(default_factory=list, max_length=32)
    reason: Note


class HumanEscalateCommand(HumanCommand):
    expected_version: VersionString
    expected_human_token: VersionString
    opinion: Note
    escalation_code: Annotated[
        str, Field(min_length=2, max_length=64, pattern=r"^[a-z][a-z0-9_.-]*$")
    ] = "manual_escalate"
    overdue: bool = False
    reason: Note

    @field_validator("escalation_code")
    @classmethod
    def clean_code(cls, v: str) -> str:
        return v.strip()


def public_decision(row: dict) -> dict:
    return {
        "id": str(row["id"]),
        "project_id": str(row["project_id"]),
        "instance_id": str(row["instance_id"]),
        "step_generation": int(row["step_generation"]),
        "step_id": row["step_id"],
        "human_token": str(row["human_token"]),
        "action": row["action"],
        "decision_outcome": row["decision_outcome"],
        "opinion": row["opinion"],
        "reason": row["reason"],
        "evidence_refs": list(row["evidence_refs"]),
        "assignee_account_id": str(row["assignee_account_id"])
        if row["assignee_account_id"]
        else None,
        "actor_account_id": str(row["actor_account_id"]),
        "actor_subject_id": str(row["actor_subject_id"]),
        "authoritative_event_id": str(row["authoritative_event_id"]),
        "occurred_at": row["occurred_at"].astimezone(UTC).isoformat(),
    }


def public_todo(row: dict) -> dict:
    present = sorted({str(ref["evidence_kind"]) for ref in row["evidence_refs"]})
    return {
        "instance_id": str(row["instance_id"]),
        "project_id": str(row["project_id"]),
        "template_id": str(row["template_id"]),
        "template_revision": str(row["template_revision"]),
        "subject_kind": row["subject_kind"],
        "subject_id": str(row["subject_id"]),
        "status": row["status"],
        "current_step_id": row["current_step_id"],
        "step_generation": int(row["step_generation"]),
        "version": str(row["version"]),
        "human_token": str(row["human_token"]),
        "assignee_account_id": str(row["assignee_account_id"])
        if row["assignee_account_id"]
        else None,
        "deadline_at": row["deadline_at"].astimezone(UTC).isoformat()
        if row["deadline_at"]
        else None,
        "overdue": bool(row["overdue"]),
        "required_evidence": list(row["required_evidence"]),
        "present_evidence_kinds": present,
        "decision_count": int(row["decision_count"]),
        "updated_at": row["updated_at"].astimezone(UTC).isoformat(),
    }


def _merge_evidence_refs(existing: list[dict], incoming: list) -> list[dict]:
    merged: list[dict] = []
    seen: dict[tuple[str, str], int] = {}
    for item in existing:
        copy = dict(item)
        key = (str(copy["evidence_kind"]), str(copy["ref_id"]))
        seen[key] = len(merged)
        merged.append(copy)
    for item in incoming:
        dumped = item.model_dump(mode="json")
        key = (str(dumped["evidence_kind"]), str(dumped["ref_id"]))
        if key in seen:
            merged[seen[key]] = dumped
        else:
            seen[key] = len(merged)
            merged.append(dumped)
    return merged


def _work_authors(conn, ns: str, project_id: UUID, instance_id: UUID) -> frozenset[UUID]:
    steps = repo.list_steps(conn, ns, project_id, instance_id)
    account_ids = [
        s["actor_account_id"]
        for s in steps
        if s["step_kind"] == "work" and s["actor_account_id"] is not None
    ]
    if not account_ids:
        return frozenset()
    return frozenset(
        conn.execute(
            text(f"SELECT actor_subject_id FROM {ns}.accounts WHERE id = ANY(:ids)"),
            {"ids": account_ids},
        ).scalars()
    )


def _verify_target_expert(
    svc, conn, ns: str, *, project_id: UUID, inst: dict, target_account_id: UUID
) -> UUID:
    auth = svc.auth_svc
    try:
        principal = auth._principal(conn, target_account_id)
    except AuthError:
        raise AuthError("AUTH_FORBIDDEN", 403) from None
    context = auth._project(conn, principal, project_id)
    inputs = auth._lock_inputs(conn, principal, context)
    authors = _work_authors(conn, ns, project_id, inst["id"])
    facts = ResourceFacts(
        ResourceRef("sop_instance", inst["id"]),
        project_id,
        inst["version"],
        frozenset({"sop.template.read", "sop.draft", "sop.review", "sop.publish"}),
        "metadata",
        professional_scope=inst["frozen_definition"]["professional_scope"],
        evidence_ready=True,
        authors_complete=bool(authors),
        authors=authors,
        professional_required=True,
    )
    now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
    auth._evaluate(principal, context, facts, "sop.review", inputs, now)
    return principal.account_id


def _lock_human_step(
    conn,
    ns: str,
    *,
    project_id: UUID,
    instance_id: UUID,
    expected_version: str,
    expected_human_token: str,
) -> tuple[dict, dict]:
    inst = repo.find_instance(conn, ns, project_id, instance_id, lock=True)
    if inst is None:
        raise AuthError("RESOURCE_UNAVAILABLE", 404)
    exp_token = int(expected_human_token)
    cur_step = repo.find_step(conn, ns, project_id, instance_id, inst["step_generation"], lock=True)
    if cur_step is None:
        raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
    if cur_step["step_kind"] != "expert_review":
        if repo.has_human_decision_for_token(conn, ns, project_id, instance_id, exp_token):
            raise AuthError("SOP_HUMAN_TOKEN_CONFLICT", 409)
        raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
    if int(cur_step["human_token"]) != exp_token:
        raise AuthError("SOP_HUMAN_TOKEN_CONFLICT", 409)
    if inst["status"] != "waiting_human":
        raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
    if inst["version"] != int(expected_version):
        raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
    return dict(inst), dict(cur_step)


def _record_command_key(
    conn,
    ns: str,
    *,
    project_id: UUID,
    instance_id: UUID,
    decision,
    action: str,
    key_digest: str,
    fingerprint: str,
    event_id: UUID,
) -> None:
    conn.execute(
        text(
            f"INSERT INTO {ns}.sop_instance_command_keys ("
            "id, project_id, instance_id, account_id, actor_id, action, key_digest, fingerprint, event_id"
            ") VALUES ("
            "gen_random_uuid(), :p, :inst, :acc, :actor, :act, :kd, :fp, :ev"
            ")"
        ),
        {
            "p": project_id,
            "inst": instance_id,
            "acc": decision.principal.account_id,
            "actor": decision.principal.actor_subject_id,
            "act": action,
            "kd": key_digest,
            "fp": fingerprint,
            "ev": event_id,
        },
    )


def _check_assignee_or_manager(decision, cur_step: dict) -> None:
    assignee = cur_step["assignee_account_id"]
    if assignee is None or assignee == decision.principal.account_id:
        return
    if ProjectRole.PROJECT_MANAGER in decision.project.roles:
        return
    raise AuthError("AUTH_FORBIDDEN", 403)


def _run_human_command(
    svc,
    token: str | None,
    project_id: UUID,
    instance_id: UUID,
    op_kind: str,
    command: HumanCommand,
    *,
    key: str,
    request_id: UUID,
    apply,
) -> dict:
    from citong.modules.sop.runtime import _ActionWrite, _digest_key

    svc._parse_key(key)
    key_digest = _digest_key(svc.auth.rate_key, f"{op_kind}:{instance_id}:{key}")
    fingerprint = hashlib.sha256(
        canonical(
            {
                "op": op_kind,
                "instance_id": str(instance_id),
                "cmd": command.model_dump(mode="json"),
            }
        )
    ).hexdigest()
    req = _ActionWrite(action=op_kind, key_digest=key_digest, fingerprint=fingerprint)
    with svc.auth_svc.command(
        token,
        project_id,
        f"sop-instance-{op_kind}",
        ResourceRef("sop_instance", instance_id),
        req,
        request_id=request_id,
    ) as (conn, authorized):
        decision = authorized.decisions[0]
        ns = repo.ensure_human_nodes_schema(conn, svc.schema)
        replay = svc._replay_command_if_present(
            conn, ns, authorized, fingerprint, project_id, instance_id
        )
        if replay is not None:
            return replay
        inst, cur_step = _lock_human_step(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            expected_version=command.expected_version,
            expected_human_token=command.expected_human_token,
        )
        ev_id = apply(
            conn=conn,
            ns=ns,
            decision=decision,
            inst=inst,
            cur_step=cur_step,
            key_digest=key_digest,
            fingerprint=fingerprint,
        )
        _record_command_key(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            decision=decision,
            action=op_kind,
            key_digest=key_digest,
            fingerprint=fingerprint,
            event_id=ev_id,
        )
        return svc._public_instance(
            conn, ns, dict(repo.find_instance(conn, ns, project_id, instance_id))
        )


def human_todos(
    svc,
    token: str | None,
    project_id: UUID,
    *,
    limit: int = 50,
    assignee_only: bool = False,
    overdue_only: bool = False,
    request_id: UUID | None = None,
) -> dict:
    with svc.auth_svc.resources(
        token,
        project_id,
        "sop.template.read",
        (ResourceRef("sop_instance_collection", project_id),),
        request_id=request_id,
    ) as (conn, decisions):
        ns = repo.ensure_human_nodes_schema(conn, svc.schema)
        assignee_id = decisions[0].principal.account_id if assignee_only else None
        rows = repo.list_human_todos(
            conn,
            ns,
            project_id,
            limit=limit,
            assignee_account_id=assignee_id,
            overdue_only=overdue_only,
        )
        return {
            "items": [public_todo(dict(r)) for r in rows],
            "evaluated_at": decisions[0].evaluated_at.astimezone(UTC).isoformat(),
        }


def human_decisions(
    svc,
    token: str | None,
    project_id: UUID,
    instance_id: UUID,
    *,
    request_id: UUID | None = None,
) -> dict:
    with svc.auth_svc.resources(
        token,
        project_id,
        "sop.template.read",
        (ResourceRef("sop_instance", instance_id),),
        request_id=request_id,
    ) as (conn, decisions):
        ns = repo.ensure_human_nodes_schema(conn, svc.schema)
        if repo.find_instance(conn, ns, project_id, instance_id) is None:
            raise AuthError("RESOURCE_UNAVAILABLE", 404)
        rows = repo.list_human_decisions(conn, ns, project_id, instance_id)
        return {
            "instance_id": str(instance_id),
            "items": [public_decision(dict(r)) for r in rows],
            "evaluated_at": decisions[0].evaluated_at.astimezone(UTC).isoformat(),
        }


def human_reassign(
    svc,
    token: str | None,
    project_id: UUID,
    instance_id: UUID,
    command: HumanReassignCommand,
    *,
    key: str,
    request_id: UUID,
) -> dict:
    def apply(
        *, conn, ns: str, decision, inst: dict, cur_step: dict, key_digest: str, fingerprint: str
    ) -> UUID:
        target_account = _verify_target_expert(
            svc,
            conn,
            ns,
            project_id=project_id,
            inst=inst,
            target_account_id=command.target_assignee_account_id,
        )
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        old_token = int(cur_step["human_token"])
        new_token = old_token + 1
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instance_steps SET "
                "assignee_account_id=:ass, human_token=:htok WHERE id=:sid"
            ),
            {"ass": target_account, "htok": new_token, "sid": cur_step["id"]},
        )
        conn.execute(
            text(f"UPDATE {ns}.sop_instances SET version=:ver, updated_at=:now WHERE id=:id"),
            {"ver": inst["version"] + 1, "now": now, "id": instance_id},
        )
        ev_id = repo.append_event(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=inst["step_generation"],
            from_status="waiting_human",
            to_status="waiting_human",
            event_type="reassigned",
            step_id=cur_step["step_id"],
            actor_account_id=decision.principal.account_id,
            job_id=None,
            key_digest=key_digest,
            fingerprint=fingerprint,
            dedupe_key=None,
            request_id=request_id,
            detail={
                "assignee_account_id": str(target_account),
                "previous_assignee_account_id": str(cur_step["assignee_account_id"])
                if cur_step["assignee_account_id"]
                else None,
                "previous_human_token": str(old_token),
                "new_human_token": str(new_token),
                "opinion": command.opinion,
                "reason": command.reason,
            },
        )
        repo.insert_human_decision(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=inst["step_generation"],
            step_id=cur_step["step_id"],
            human_token=old_token,
            action="human_reassign",
            decision_outcome="reassigned",
            opinion=command.opinion,
            reason=command.reason,
            evidence_refs=list(cur_step["evidence_refs"]),
            assignee_account_id=target_account,
            actor_account_id=decision.principal.account_id,
            actor_subject_id=decision.principal.actor_subject_id,
            authorization_input_ids=list(decision.input_record_ids),
            authoritative_event_id=ev_id,
        )
        return ev_id

    return _run_human_command(
        svc,
        token,
        project_id,
        instance_id,
        "human_reassign",
        command,
        key=key,
        request_id=request_id,
        apply=apply,
    )


def human_pause(
    svc,
    token: str | None,
    project_id: UUID,
    instance_id: UUID,
    command: HumanPauseCommand,
    *,
    key: str,
    request_id: UUID,
) -> dict:
    def apply(
        *, conn, ns: str, decision, inst: dict, cur_step: dict, key_digest: str, fingerprint: str
    ) -> UUID:
        _check_assignee_or_manager(decision, cur_step)
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        old_token = int(cur_step["human_token"])
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instance_steps SET "
                "status='paused', human_token=:htok, decision_outcome='paused', "
                "decision_reason=:op, actor_account_id=:actor WHERE id=:sid"
            ),
            {
                "htok": old_token + 1,
                "op": command.opinion,
                "actor": decision.principal.account_id,
                "sid": cur_step["id"],
            },
        )
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instances SET "
                "status='paused', version=:ver, resume_step_id=:rstep, updated_at=:now "
                "WHERE id=:id"
            ),
            {
                "ver": inst["version"] + 1,
                "rstep": cur_step["step_id"],
                "now": now,
                "id": instance_id,
            },
        )
        ev_id = repo.append_event(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=inst["step_generation"],
            from_status="waiting_human",
            to_status="paused",
            event_type="paused",
            step_id=cur_step["step_id"],
            actor_account_id=decision.principal.account_id,
            job_id=None,
            key_digest=key_digest,
            fingerprint=fingerprint,
            dedupe_key=None,
            request_id=request_id,
            detail={
                "resume_step_id": cur_step["step_id"],
                "human_token": str(old_token),
                "opinion": command.opinion,
                "reason": command.reason,
            },
        )
        repo.insert_human_decision(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=inst["step_generation"],
            step_id=cur_step["step_id"],
            human_token=old_token,
            action="human_pause",
            decision_outcome="paused",
            opinion=command.opinion,
            reason=command.reason,
            evidence_refs=list(cur_step["evidence_refs"]),
            assignee_account_id=cur_step["assignee_account_id"],
            actor_account_id=decision.principal.account_id,
            actor_subject_id=decision.principal.actor_subject_id,
            authorization_input_ids=list(decision.input_record_ids),
            authoritative_event_id=ev_id,
        )
        return ev_id

    return _run_human_command(
        svc,
        token,
        project_id,
        instance_id,
        "human_pause",
        command,
        key=key,
        request_id=request_id,
        apply=apply,
    )


def human_supplement(
    svc,
    token: str | None,
    project_id: UUID,
    instance_id: UUID,
    command: HumanSupplementCommand,
    *,
    key: str,
    request_id: UUID,
) -> dict:
    def apply(
        *, conn, ns: str, decision, inst: dict, cur_step: dict, key_digest: str, fingerprint: str
    ) -> UUID:
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        old_token = int(cur_step["human_token"])
        new_token = old_token + 1
        merged_refs = _merge_evidence_refs(list(cur_step["evidence_refs"]), command.evidence_refs)
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instance_steps SET "
                "evidence_refs=CAST(:evrefs AS jsonb), human_token=:htok WHERE id=:sid"
            ),
            {
                "evrefs": json.dumps(merged_refs, ensure_ascii=False),
                "htok": new_token,
                "sid": cur_step["id"],
            },
        )
        conn.execute(
            text(f"UPDATE {ns}.sop_instances SET version=:ver, updated_at=:now WHERE id=:id"),
            {"ver": inst["version"] + 1, "now": now, "id": instance_id},
        )
        ev_id = repo.append_event(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=inst["step_generation"],
            from_status="waiting_human",
            to_status="waiting_human",
            event_type="supplement_submitted",
            step_id=cur_step["step_id"],
            actor_account_id=decision.principal.account_id,
            job_id=None,
            key_digest=key_digest,
            fingerprint=fingerprint,
            dedupe_key=None,
            request_id=request_id,
            detail={
                "added_evidence_refs": [e.model_dump(mode="json") for e in command.evidence_refs],
                "previous_human_token": str(old_token),
                "new_human_token": str(new_token),
                "opinion": command.opinion,
                "reason": command.reason,
            },
        )
        repo.insert_human_decision(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=inst["step_generation"],
            step_id=cur_step["step_id"],
            human_token=old_token,
            action="human_supplement",
            decision_outcome="supplemented",
            opinion=command.opinion,
            reason=command.reason,
            evidence_refs=merged_refs,
            assignee_account_id=cur_step["assignee_account_id"],
            actor_account_id=decision.principal.account_id,
            actor_subject_id=decision.principal.actor_subject_id,
            authorization_input_ids=list(decision.input_record_ids),
            authoritative_event_id=ev_id,
        )
        return ev_id

    return _run_human_command(
        svc,
        token,
        project_id,
        instance_id,
        "human_supplement",
        command,
        key=key,
        request_id=request_id,
        apply=apply,
    )


def human_sign(
    svc,
    token: str | None,
    project_id: UUID,
    instance_id: UUID,
    command: HumanSignCommand,
    *,
    key: str,
    request_id: UUID,
) -> dict:
    def apply(
        *, conn, ns: str, decision, inst: dict, cur_step: dict, key_digest: str, fingerprint: str
    ) -> UUID:
        if (
            cur_step["assignee_account_id"] is not None
            and cur_step["assignee_account_id"] != decision.principal.account_id
        ):
            raise AuthError("AUTH_FORBIDDEN", 403)
        _, steps_by_id = svc._steps_map(inst["frozen_definition"])
        cur_model = steps_by_id[cur_step["step_id"]]
        combined_refs = _merge_evidence_refs(list(cur_step["evidence_refs"]), command.evidence_refs)
        if command.decision_outcome == "confirmed":
            required = {k for k in cur_model.required_evidence if k != "review_decision"}
            provided = {item["evidence_kind"] for item in combined_refs}
            if required - provided:
                raise AuthError("SOP_INSTANCE_EVIDENCE_MISSING", 409)

        next_id = next_step(cur_model, {"decision": command.decision_outcome})
        next_model = steps_by_id[next_id]
        next_status, outcome, resume_at = svc._status_for_step(next_model)
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        old_token = int(cur_step["human_token"])
        new_gen = inst["step_generation"] + 1
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instance_steps SET "
                "status='completed', evidence_refs=CAST(:evrefs AS jsonb), "
                "submitted_facts=CAST(:facts AS jsonb), human_token=:htok, "
                "decision_outcome=:dout, decision_reason=:dres, actor_account_id=:actor, "
                "completed_at=:now WHERE id=:sid"
            ),
            {
                "evrefs": json.dumps(combined_refs, ensure_ascii=False),
                "facts": json.dumps({"decision": command.decision_outcome}),
                "htok": old_token + 1,
                "dout": command.decision_outcome,
                "dres": command.opinion,
                "actor": decision.principal.account_id,
                "now": now,
                "sid": cur_step["id"],
            },
        )
        job_id = svc._enqueue_entry_check(
            conn,
            decision,
            project_id,
            instance_id,
            inst["version"] + 1,
            new_gen,
            next_model,
            inst["frozen_definition"],
            combined_refs,
            {"decision": command.decision_outcome},
            request_id,
        )
        repo.insert_step(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=new_gen,
            step_id=next_model.id,
            step_kind=next_model.kind,
            step_owner=next_model.owner,
            status="waiting_human"
            if next_status == "waiting_human"
            else ("completed" if next_model.kind == "end" else "running"),
            required_evidence=next_model.required_evidence,
            deadline_hours=next_model.deadline_hours,
            check_job_id=job_id,
            evidence_refs=combined_refs,
            decision_outcome=outcome,
            decision_reason=command.opinion if next_model.kind == "end" else None,
            actor_account_id=decision.principal.account_id,
            completed=(next_model.kind == "end"),
        )
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instances SET "
                "status=:st, current_step_id=:cur, step_generation=:sgen, version=:ver, "
                "terminal_outcome=:tout, resume_step_id=:rstep, active_job_id=:job, updated_at=:now "
                "WHERE id=:id"
            ),
            {
                "st": next_status,
                "cur": next_model.id,
                "sgen": new_gen,
                "ver": inst["version"] + 1,
                "tout": outcome,
                "job": job_id,
                "rstep": resume_at,
                "now": now,
                "id": instance_id,
            },
        )
        ev_id = repo.append_event(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=new_gen,
            from_status="waiting_human",
            to_status=next_status,
            event_type="human_signed",
            step_id=next_model.id,
            actor_account_id=decision.principal.account_id,
            job_id=None,
            key_digest=key_digest,
            fingerprint=fingerprint,
            dedupe_key=None,
            request_id=request_id,
            detail={
                "reviewed_step_id": cur_step["step_id"],
                "reviewed_step_generation": inst["step_generation"],
                "rule_trace": rule_trace(
                    cur_model, {"decision": command.decision_outcome}, combined_refs
                ),
                "human_token": str(old_token),
                "decision_outcome": command.decision_outcome,
                "opinion": command.opinion,
                "reason": command.reason,
                "resume_step_id": resume_at,
                "terminal_outcome": outcome,
            },
        )
        repo.insert_human_decision(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=inst["step_generation"],
            step_id=cur_step["step_id"],
            human_token=old_token,
            action="human_sign",
            decision_outcome=command.decision_outcome,
            opinion=command.opinion,
            reason=command.reason,
            evidence_refs=combined_refs,
            assignee_account_id=cur_step["assignee_account_id"] or decision.principal.account_id,
            actor_account_id=decision.principal.account_id,
            actor_subject_id=decision.principal.actor_subject_id,
            authorization_input_ids=list(decision.input_record_ids),
            authoritative_event_id=ev_id,
        )
        return ev_id

    return _run_human_command(
        svc,
        token,
        project_id,
        instance_id,
        "human_sign",
        command,
        key=key,
        request_id=request_id,
        apply=apply,
    )


def human_escalate(
    svc,
    token: str | None,
    project_id: UUID,
    instance_id: UUID,
    command: HumanEscalateCommand,
    *,
    key: str,
    request_id: UUID,
) -> dict:
    def apply(
        *, conn, ns: str, decision, inst: dict, cur_step: dict, key_digest: str, fingerprint: str
    ) -> UUID:
        _check_assignee_or_manager(decision, cur_step)
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        old_token = int(cur_step["human_token"])
        is_overdue = command.overdue or (
            cur_step["deadline_at"] is not None and cur_step["deadline_at"] < now
        )
        outcome = "overdue_escalated" if is_overdue else "escalate"
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instance_steps SET "
                "status='escalated', human_token=:htok, decision_outcome=:dout, "
                "decision_reason=:op, actor_account_id=:actor, completed_at=:now "
                "WHERE id=:sid"
            ),
            {
                "htok": old_token + 1,
                "dout": outcome,
                "op": command.opinion,
                "actor": decision.principal.account_id,
                "now": now,
                "sid": cur_step["id"],
            },
        )
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instances SET "
                "status='escalated', version=:ver, terminal_outcome='escalated', "
                "last_error_code=:ecode, failure_reason=:fres, updated_at=:now WHERE id=:id"
            ),
            {
                "ver": inst["version"] + 1,
                "ecode": command.escalation_code,
                "fres": command.opinion,
                "now": now,
                "id": instance_id,
            },
        )
        ev_id = repo.append_event(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=inst["step_generation"],
            from_status="waiting_human",
            to_status="escalated",
            event_type="human_escalated",
            step_id=cur_step["step_id"],
            actor_account_id=decision.principal.account_id,
            job_id=None,
            key_digest=key_digest,
            fingerprint=fingerprint,
            dedupe_key=None,
            request_id=request_id,
            detail={
                "escalation_code": command.escalation_code,
                "decision_outcome": outcome,
                "human_token": str(old_token),
                "opinion": command.opinion,
                "reason": command.reason,
                "auto_approved": False,
            },
        )
        repo.insert_human_decision(
            conn,
            ns,
            project_id=project_id,
            instance_id=instance_id,
            step_generation=inst["step_generation"],
            step_id=cur_step["step_id"],
            human_token=old_token,
            action="human_escalate",
            decision_outcome=outcome,
            opinion=command.opinion,
            reason=command.reason,
            evidence_refs=list(cur_step["evidence_refs"]),
            assignee_account_id=cur_step["assignee_account_id"],
            actor_account_id=decision.principal.account_id,
            actor_subject_id=decision.principal.actor_subject_id,
            authorization_input_ids=list(decision.input_record_ids),
            authoritative_event_id=ev_id,
        )
        return ev_id

    return _run_human_command(
        svc,
        token,
        project_id,
        instance_id,
        "human_escalate",
        command,
        key=key,
        request_id=request_id,
        apply=apply,
    )
