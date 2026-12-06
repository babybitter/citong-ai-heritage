import base64
import hashlib
import hmac
import json
import re
from datetime import UTC, datetime
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator
from sqlalchemy import text

from citong.api.contracts import VersionString
from citong.modules.assets.commands import Command, Note, canonical
from citong.modules.authorization.models import CommandLookup, ResourceFacts, ResourceRef
from citong.modules.authorization.policy import POLICY_VERSION
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.repository import lock_domain, row
from citong.modules.jobs import repository as job_repo
from citong.modules.jobs.models import (
    JobExecutionResult,
    JobFencingError,
    JobKindSpec,
    RetryPolicy,
)
from citong.modules.sop import runtime_repo as repo
from citong.modules.sop.definition import (
    RULE_VERSION,
    TemplateDefinition,
    next_step,
    parse_for_use,
    rule_trace,
    validate_facts,
)

KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,128}")
SUBJECT_KINDS = ("inspection", "observation", "followup", "condition")
INSTANCE_STATUSES = frozenset(
    {"running", "waiting_human", "paused", "failed", "completed", "cancelled", "escalated"}
)


def _digest_key(rate_key: bytes, key: str) -> str:
    return hmac.digest(
        rate_key, b"citong-sop-runtime-idempotency-v1\0" + key.encode("ascii"), "sha256"
    ).hex()


class EvidenceRefInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_kind: StrictStr = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]{0,63}$")
    ref_id: UUID
    ref_version: VersionString | None = None


class CreateInstanceCommand(Command):
    template_id: UUID
    subject_kind: StrictStr = Field(pattern=r"^(inspection|observation|followup|condition)$")
    subject_id: UUID
    subject_version: VersionString
    evidence_refs: list[EvidenceRefInput] = Field(default_factory=list, max_length=32)
    facts: dict[str, StrictStr] = Field(default_factory=dict)
    reason: Note
    _validate_facts = field_validator("facts")(validate_facts)


class AdvanceInstanceCommand(Command):
    expected_version: VersionString
    facts: dict[str, StrictStr] = Field(default_factory=dict)
    evidence_refs: list[EvidenceRefInput] = Field(default_factory=list, max_length=32)
    dedupe_key: StrictStr | None = Field(default=None, min_length=4, max_length=128)
    reason: Note
    _validate_facts = field_validator("facts")(validate_facts)


class InstanceActionCommand(Command):
    expected_version: VersionString
    reason: Note


class EscalateInstanceCommand(Command):
    expected_version: VersionString
    reason: Note
    escalation_code: StrictStr = Field(
        default="MANUAL_ESCALATION", min_length=2, max_length=64, pattern=r"^[A-Z][A-Z0-9_]{1,63}$"
    )


class SopInstanceCollectionAdapter:
    def __init__(self, service):
        self.service = service

    def resolve(self, conn, identity: UUID, *, lock: bool) -> ResourceFacts | None:
        found = conn.execute(
            text(f"SELECT id FROM {self.service.ns}.projects WHERE id=:id"), {"id": identity}
        ).scalar_one_or_none()
        if found is None:
            return None
        return ResourceFacts(
            ResourceRef("sop_instance_collection", identity),
            identity,
            1,
            frozenset({"sop.template.read", "sop.draft"}),
            "metadata",
            professional_required=False,
        )

    def list_ids(self, conn, project_id: UUID) -> list[UUID]:
        return [project_id]


class SopInstanceAdapter:
    def __init__(self, service):
        self.service = service

    def resolve(self, conn, identity: UUID, *, lock: bool) -> ResourceFacts | None:
        ns = repo.ensure_sop_runtime_schema(conn, self.service.schema)
        item = repo.find_instance_by_id(conn, ns, identity, lock=lock)
        if item is None:
            return None
        steps = repo.list_steps(conn, ns, item["project_id"], identity)
        authors = frozenset(
            conn.execute(
                text(f"SELECT actor_subject_id FROM {ns}.accounts WHERE id = ANY(:ids)"),
                {
                    "ids": [
                        s["actor_account_id"]
                        for s in steps
                        if s["step_kind"] == "work" and s["actor_account_id"] is not None
                    ]
                },
            ).scalars()
            if any(s["step_kind"] == "work" and s["actor_account_id"] for s in steps)
            else []
        )
        current_step = steps[-1] if steps else None
        required = set(current_step["required_evidence"]) if current_step else set()
        provided = (
            {item_ref["evidence_kind"] for item_ref in current_step["evidence_refs"]}
            if current_step
            else set()
        )
        evidence_ready = (
            (current_step is not None and current_step["step_kind"] in {"expert_review", "end"})
            or not required
            or required <= provided
        )
        return ResourceFacts(
            ResourceRef("sop_instance", identity),
            item["project_id"],
            item["version"],
            frozenset({"sop.template.read", "sop.draft", "sop.review", "sop.publish"}),
            "metadata",
            professional_scope=item["frozen_definition"]["professional_scope"],
            evidence_ready=evidence_ready,
            authors_complete=bool(authors),
            authors=authors,
            professional_required=True,
        )

    def list_ids(self, conn, project_id: UUID) -> list[UUID]:
        ns = repo.ensure_sop_runtime_schema(conn, self.service.schema)
        return (
            conn.execute(
                text(f"SELECT id FROM {ns}.sop_instances WHERE project_id=:p ORDER BY id"),
                {"p": project_id},
            )
            .scalars()
            .all()
        )


class _CreateWrite:
    def __init__(
        self,
        *,
        template_id: UUID,
        subject_kind: str,
        subject_id: UUID,
        key_digest: str,
        fingerprint: str,
    ):
        self.template_id = template_id
        self.subject_kind = subject_kind
        self.subject_id = subject_id
        self.key_digest = key_digest
        self.fingerprint = fingerprint


class _ActionWrite:
    def __init__(self, *, action: str, key_digest: str, fingerprint: str):
        self.action = action
        self.key_digest = key_digest
        self.fingerprint = fingerprint


class _CreatePolicy:
    action = "sop.draft"

    def __init__(self, service):
        self.service = service

    def lock_scope_and_lookup(self, conn, scope, req: _CreateWrite) -> CommandLookup:
        lock_domain(conn, scope.project_id)
        ns = repo.ensure_sop_runtime_schema(conn, self.service.schema)
        prior = repo.find_instance_by_idempotency(
            conn,
            ns,
            project_id=scope.project_id,
            account_id=scope.account_id,
            template_id=req.template_id,
            subject_kind=req.subject_kind,
            subject_id=req.subject_id,
            key_digest=req.key_digest,
        )
        if prior is None:
            return CommandLookup(scope, (scope.target,), None, "new")
        state = (
            "in_progress"
            if prior["status"] in {"running", "waiting_human", "paused"}
            else ("succeeded" if prior["status"] == "completed" else "rejected")
        )
        return CommandLookup(scope, (scope.target,), prior["operation_id"], state)

    def check_result_visibility(self, conn, lookup: CommandLookup, decisions) -> None:
        ns = repo.ensure_sop_runtime_schema(conn, self.service.schema)
        prior = repo.find_instance_by_operation(conn, ns, lookup.operation_id)
        if (
            prior is None
            or prior["project_id"] != lookup.scope.project_id
            or prior["created_by_account_id"] != lookup.scope.account_id
            or prior["created_by_actor_id"] != lookup.scope.actor_subject_id
        ):
            raise AuthError("RESOURCE_UNAVAILABLE", 404)


class _InstanceCommandPolicy:
    def __init__(self, service, op_kind: str, action: str = "sop.draft"):
        self.service = service
        self.op_kind = op_kind
        self.action = action

    def lock_scope_and_lookup(self, conn, scope, req: _ActionWrite) -> CommandLookup:
        lock_domain(conn, scope.project_id)
        ns = repo.ensure_sop_runtime_schema(conn, self.service.schema)
        found = row(
            conn,
            f"SELECT k.id,i.status FROM {ns}.sop_instance_command_keys k "
            f"JOIN {ns}.sop_instances i ON i.id=k.instance_id "
            "WHERE k.project_id=:p AND k.account_id=:a AND k.actor_id=:actor "
            "AND k.instance_id=:inst AND k.action=:act AND k.key_digest=:kd",
            {
                "p": scope.project_id,
                "a": scope.account_id,
                "actor": scope.actor_subject_id,
                "inst": scope.target.id,
                "act": self.op_kind,
                "kd": req.key_digest,
            },
        )
        if found is None:
            return CommandLookup(scope, (scope.target,), None, "new")
        state = (
            "in_progress"
            if found["status"] in {"running", "waiting_human", "paused"}
            else ("succeeded" if found["status"] == "completed" else "rejected")
        )
        return CommandLookup(scope, (scope.target,), found["id"], state)

    def check_result_visibility(self, conn, lookup: CommandLookup, decisions) -> None:
        ns = repo.ensure_sop_runtime_schema(conn, self.service.schema)
        found = row(
            conn,
            f"SELECT * FROM {ns}.sop_instance_command_keys WHERE id=:id",
            {"id": lookup.operation_id},
        )
        if (
            found is None
            or found["project_id"] != lookup.scope.project_id
            or found["account_id"] != lookup.scope.account_id
            or found["actor_id"] != lookup.scope.actor_subject_id
        ):
            raise AuthError("RESOURCE_UNAVAILABLE", 404)


class SopRuntimeService:
    def __init__(
        self,
        authorization,
        *,
        sop_service,
        job_service,
        check_evaluator=None,
    ):
        self.auth_svc = authorization
        self.auth = authorization.auth
        self.ns = authorization.ns
        self.schema = self.auth.settings.auth_schema
        self.sop_service = sop_service
        self.jobs = job_service
        self.check_evaluator = check_evaluator

        authorization.adapters["sop_instance_collection"] = SopInstanceCollectionAdapter(self)
        authorization.adapters["sop_instance"] = SopInstanceAdapter(self)
        authorization.command_policies["sop-instance-create"] = _CreatePolicy(self)
        for op in (
            "advance",
            "resume",
            "retry",
            "escalate",
            "cancel",
            "human_reassign",
            "human_pause",
            "human_supplement",
            "human_escalate",
        ):
            authorization.command_policies[f"sop-instance-{op}"] = _InstanceCommandPolicy(self, op)
        authorization.command_policies["sop-instance-human_sign"] = _InstanceCommandPolicy(
            self, "human_sign", action="sop.review"
        )
        if self.jobs is not None:
            self.jobs.register_kind(
                JobKindSpec(
                    kind="sop.step_check",
                    required_action="sop.draft",
                    handler=self._handle_step_check_job,
                    default_retry=RetryPolicy(
                        max_attempts=3,
                        initial_backoff_ms=30,
                        backoff_multiplier=1.0,
                        lease_seconds=30,
                    ),
                    allowed_target_kinds=frozenset({"sop_instance"}),
                    on_terminal_failure=self._on_check_job_terminal_failure,
                )
            )

    def _require_jobs(self):
        if self.jobs is None or self.jobs.queue is None:
            raise AuthError("SOP_INSTANCE_UNAVAILABLE", 503)
        return self.jobs

    def _parse_key(self, key: str) -> str:
        if not isinstance(key, str) or not KEY_PATTERN.fullmatch(key):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        return key

    def _steps_map(self, raw_definition: dict) -> tuple[TemplateDefinition, dict]:
        parsed = TemplateDefinition.model_validate(raw_definition)
        parse_for_use(parsed)
        return parsed, {step.id: step for step in parsed.steps}

    def _next_step_id(self, step_model, facts: dict[str, str]) -> str:
        try:
            return next_step(step_model, facts)
        except Exception:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None

    def _status_for_step(self, step_model) -> tuple[str, str | None, str | None]:
        if step_model.kind == "check":
            return "running", None, None
        if step_model.kind == "expert_review":
            return "waiting_human", None, None
        if step_model.kind == "work":
            return "running", None, None
        outcome = step_model.outcome
        if outcome == "finished":
            return "completed", "finished", None
        if outcome == "escalated":
            return "escalated", "escalated", None
        return "paused", outcome, step_model.resume_at

    def _validate_step_evidence(self, step_model, evidence_refs: list[dict], target_model):
        if step_model.kind == "work":
            if target_model.outcome in {"blocked", "returned", "escalated"}:
                return
            required = set(step_model.required_evidence)
            provided = {item["evidence_kind"] for item in evidence_refs}
            missing = required - provided
            if missing:
                raise AuthError("SOP_INSTANCE_EVIDENCE_MISSING", 409)

    @staticmethod
    def _evaluate_check_step(step_model, input_facts, evidence_refs) -> dict[str, str]:
        facts = dict(input_facts)
        required = set(step_model.required_evidence)
        provided = {item["evidence_kind"] for item in evidence_refs}
        validate_facts(facts)
        missing = required - provided
        fact_names = {edge.when.fact for edge in step_model.edges if edge.when is not None}
        if "evidence" in fact_names and (missing or "evidence" not in facts):
            facts["evidence"] = "missing" if missing else "complete"
        if "feedback" in fact_names and (missing or "feedback" not in facts):
            facts["feedback"] = "missing" if missing else "received"
        return facts

    def _handle_step_check_job(self, claimed) -> JobExecutionResult:
        payload = dict(claimed.input_snapshot["payload"])
        instance_id = UUID(str(payload["instance_id"]))
        expected_gen = int(payload["step_generation"])
        definition = TemplateDefinition.model_validate(payload["frozen_definition"])
        steps = {s.id: s for s in definition.steps}
        step_model = steps[payload["step_id"]]
        if step_model.kind != "check":
            raise ValueError("expected_automatic_check")
        refs = payload.get("evidence_refs", [])
        inputs = (
            self.check_evaluator(step_model, payload)
            if self.check_evaluator
            else payload.get("facts", {})
        )
        facts = self._evaluate_check_step(step_model, inputs, refs)
        next_id = self._next_step_id(step_model, facts)
        evidence_refs = payload.get("evidence_refs", [])
        if set(step_model.required_evidence) - {
            r["evidence_kind"] for r in evidence_refs
        } and steps[next_id].outcome not in {"blocked", "returned", "escalated"}:
            raise ValueError("missing_evidence_cannot_advance")
        return JobExecutionResult(
            result_payload={
                "instance_id": str(instance_id),
                "step_generation": expected_gen,
                "from_step_id": step_model.id,
                "evaluated_facts": facts,
                "next_step_id": next_id,
            },
            result_key=f"sop-check:{instance_id}:{expected_gen}",
            result_summary={"next_step_id": next_id, "step_generation": expected_gen},
            on_commit=lambda conn, job: self._commit_check_transition(
                conn,
                job=job,
                instance_id=instance_id,
                expected_gen=expected_gen,
                next_id=next_id,
                evaluated_facts=facts,
                evidence_refs=payload.get("evidence_refs", []),
                input_facts=inputs,
            ),
        )

    def _commit_check_transition(
        self,
        conn,
        *,
        job: dict,
        instance_id: UUID,
        expected_gen: int,
        next_id: str,
        evaluated_facts: dict[str, str],
        evidence_refs: list[dict],
        input_facts: dict[str, str],
    ) -> None:
        ns = repo.ensure_sop_runtime_schema(conn, self.schema)
        inst = repo.find_instance_by_id(conn, ns, instance_id, lock=True)
        if (
            inst is None
            or inst["status"] != "running"
            or inst["step_generation"] != expected_gen
            or inst["active_job_id"] != job["id"]
        ):
            raise JobFencingError("SOP_INSTANCE_STATE_CONFLICT")
        dedupe = f"check-commit:{instance_id}:{expected_gen}:{job['id']}"
        if repo.find_event_by_dedupe(conn, ns, inst["project_id"], instance_id, dedupe):
            return
        _, steps_by_id = self._steps_map(inst["frozen_definition"])
        current_step_row = repo.find_step(
            conn, ns, inst["project_id"], instance_id, expected_gen, lock=True
        )
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instance_steps SET "
                "status='completed', submitted_facts=CAST(:facts AS jsonb), completed_at=:now "
                "WHERE id=:sid"
            ),
            {
                "facts": json.dumps(evaluated_facts, ensure_ascii=False),
                "now": now,
                "sid": current_step_row["id"],
            },
        )
        target_step = steps_by_id[next_id]
        next_status, outcome, resume_step_id = self._status_for_step(target_step)
        new_gen = expected_gen + 1
        step_status = (
            "waiting_human"
            if next_status == "waiting_human"
            else ("completed" if target_step.kind == "end" else "running")
        )
        new_job_id = None
        if target_step.kind == "check":
            new_job_id = self._enqueue_check_job(
                conn,
                project_id=inst["project_id"],
                instance_id=instance_id,
                inst_version=inst["version"] + 1,
                step_generation=new_gen,
                step_model=target_step,
                frozen_definition=inst["frozen_definition"],
                evidence_refs=evidence_refs,
                facts=evaluated_facts,
                initiator_account_id=job["initiator_account_id"],
                initiator_actor_id=job["initiator_actor_id"],
                initiator_membership_id=job["initiator_membership_id"],
                authorization_version=job["authorization_version"],
                authorization_input_ids=list(job["authorization_input_ids"]),
                request_id=job["request_id"],
                correlation_id=job["correlation_id"],
            )
        repo.insert_step(
            conn,
            ns,
            project_id=inst["project_id"],
            instance_id=instance_id,
            step_generation=new_gen,
            step_id=target_step.id,
            step_kind=target_step.kind,
            step_owner=target_step.owner,
            status=step_status,
            required_evidence=target_step.required_evidence,
            deadline_hours=target_step.deadline_hours,
            check_job_id=new_job_id,
            evidence_refs=evidence_refs,
            decision_outcome=outcome,
            completed=(target_step.kind == "end"),
        )
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instances SET "
                "status=:st, current_step_id=:csid, step_generation=:sgen, version=version+1, "
                "terminal_outcome=:tout, resume_step_id=:res, active_job_id=:ajob, "
                "last_error_code=NULL, failure_reason=NULL, updated_at=:now "
                "WHERE id=:id"
            ),
            {
                "st": next_status,
                "csid": target_step.id,
                "sgen": new_gen,
                "tout": outcome,
                "res": resume_step_id,
                "ajob": new_job_id,
                "now": now,
                "id": instance_id,
            },
        )
        ev_type = {
            "paused": "step_blocked" if outcome == "blocked" else "step_returned",
            "escalated": "step_escalated",
            "completed": "step_completed",
        }.get(next_status, "step_entered")
        repo.append_event(
            conn,
            ns,
            project_id=inst["project_id"],
            instance_id=instance_id,
            step_generation=new_gen,
            from_status="running",
            to_status=next_status,
            event_type=ev_type,
            step_id=target_step.id,
            actor_account_id=None,
            job_id=job["id"],
            key_digest=hashlib.sha256(dedupe.encode()).hexdigest(),
            fingerprint=hashlib.sha256(
                canonical(
                    {
                        "from": inst["current_step_id"],
                        "to": target_step.id,
                        "facts": evaluated_facts,
                    }
                )
            ).hexdigest(),
            dedupe_key=dedupe,
            request_id=job["request_id"],
            detail={
                "evaluated_facts": evaluated_facts,
                "input_facts": input_facts,
                "next_step_id": target_step.id,
                "rule_trace": rule_trace(
                    steps_by_id[inst["current_step_id"]], evaluated_facts, evidence_refs
                ),
            },
        )

    def _on_check_job_terminal_failure(self, conn, job: dict, error_code: str) -> None:
        ns = repo.ensure_sop_runtime_schema(conn, self.schema)
        instance_id = UUID(str(job["target_id"]))
        inst = repo.find_instance_by_id(conn, ns, instance_id, lock=True)
        if inst is None or inst["status"] != "running" or inst["active_job_id"] != job["id"]:
            return
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instance_steps SET "
                "status='failed', decision_reason=:code, completed_at=:now "
                "WHERE project_id=:p AND instance_id=:i AND step_generation=:g"
            ),
            {
                "code": error_code,
                "now": now,
                "p": inst["project_id"],
                "i": instance_id,
                "g": inst["step_generation"],
            },
        )
        conn.execute(
            text(
                f"UPDATE {ns}.sop_instances SET "
                "status='failed', version=version+1, active_job_id=NULL, "
                "last_error_code=:code, failure_reason='check_job_failed', updated_at=:now "
                "WHERE id=:id"
            ),
            {"code": error_code, "now": now, "id": instance_id},
        )
        dedupe = f"check-failed:{instance_id}:{inst['step_generation']}:{job['id']}"
        if not repo.find_event_by_dedupe(conn, ns, inst["project_id"], instance_id, dedupe):
            repo.append_event(
                conn,
                ns,
                project_id=inst["project_id"],
                instance_id=instance_id,
                step_generation=inst["step_generation"],
                from_status="running",
                to_status="failed",
                event_type="job_failed",
                step_id=inst["current_step_id"],
                actor_account_id=None,
                job_id=job["id"],
                key_digest=hashlib.sha256(dedupe.encode()).hexdigest(),
                fingerprint=hashlib.sha256(canonical({"error_code": error_code})).hexdigest(),
                dedupe_key=dedupe,
                request_id=job["request_id"],
                detail={"error_code": error_code},
            )

    def _enqueue_check_job(
        self,
        conn,
        *,
        project_id: UUID,
        instance_id: UUID,
        inst_version: int,
        step_generation: int,
        step_model,
        frozen_definition: dict,
        evidence_refs: list[dict],
        facts: dict[str, str],
        initiator_account_id: UUID,
        initiator_actor_id: UUID,
        initiator_membership_id: UUID,
        authorization_version: int,
        authorization_input_ids: list[UUID],
        request_id: UUID,
        correlation_id: UUID,
    ) -> UUID:
        jobs_svc = self._require_jobs()
        spec = jobs_svc.kinds["sop.step_check"]
        payload = {
            "instance_id": str(instance_id),
            "step_generation": step_generation,
            "step_id": step_model.id,
            "frozen_definition": frozen_definition,
            "evidence_refs": evidence_refs,
            "facts": facts,
        }
        frozen_input = {
            "job_kind": "sop.step_check",
            "target_kind": "sop_instance",
            "target_id": str(instance_id),
            "payload": payload,
            "retry_policy": spec.default_retry.model_dump(mode="json"),
            "reason": f"sop step check {step_model.id}",
        }
        job_row = job_repo.create_job_with_outbox(
            conn,
            jobs_svc.ns,
            project_id=project_id,
            operation_id=uuid4(),
            job_kind="sop.step_check",
            required_action="sop.draft",
            target_kind="sop_instance",
            target_id=instance_id,
            authority_refs=[{"kind": "sop_instance", "id": str(instance_id)}],
            expected_versions={f"sop_instance:{instance_id}": inst_version},
            initiator_account_id=initiator_account_id,
            initiator_actor_id=initiator_actor_id,
            initiator_membership_id=initiator_membership_id,
            authorization_version=authorization_version,
            authorization_input_ids=authorization_input_ids,
            idempotency_scope_digest=hashlib.sha256(
                canonical({"p": str(project_id), "inst": str(instance_id), "gen": step_generation})
            ).hexdigest(),
            idempotency_key_id="k1",
            idempotency_key_digest=hmac.digest(
                self.auth.rate_key,
                f"citong-sop-check:{instance_id}:{step_generation}".encode(),
                "sha256",
            ).hex(),
            input_snapshot=frozen_input,
            input_digest=hashlib.sha256(canonical(frozen_input)).hexdigest(),
            retry_policy=spec.default_retry,
            request_id=request_id,
            correlation_id=correlation_id,
            queue_name=jobs_svc.queue.ready_key,
            reason=f"sop step check {step_model.id}",
        )
        return job_row["id"]

    def _enqueue_entry_check(
        self,
        conn,
        decision,
        project_id,
        instance_id,
        version,
        generation,
        step,
        definition,
        refs,
        facts,
        request_id,
    ):
        if step.kind != "check":
            return None
        return self._enqueue_check_job(
            conn,
            project_id=project_id,
            instance_id=instance_id,
            inst_version=version,
            step_generation=generation,
            step_model=step,
            frozen_definition=definition,
            evidence_refs=refs,
            facts=facts,
            initiator_account_id=decision.principal.account_id,
            initiator_actor_id=decision.principal.actor_subject_id,
            initiator_membership_id=decision.project.membership_id,
            authorization_version=decision.project.authorization_version,
            authorization_input_ids=list(decision.input_record_ids),
            request_id=request_id,
            correlation_id=request_id,
        )

    def _public_instance(self, conn, ns: str, inst: dict) -> dict:
        steps = repo.list_steps(conn, ns, inst["project_id"], inst["id"])
        actions = []
        if inst["status"] in {"running", "waiting_human", "paused", "failed"}:
            actions.append("cancel")
        if inst["status"] in {"running", "waiting_human", "paused", "failed"}:
            actions.append("escalate")
        if inst["status"] == "running" and steps and steps[-1]["step_kind"] == "work":
            actions.append("advance")
        if inst["status"] == "paused" and inst["resume_step_id"]:
            actions.append("resume")
        if inst["status"] == "failed":
            actions.append("retry")
        if inst["status"] == "waiting_human":
            actions.extend(
                [
                    "human_sign",
                    "human_reassign",
                    "human_pause",
                    "human_supplement",
                    "human_escalate",
                ]
            )
        return {
            "id": str(inst["id"]),
            "project_id": str(inst["project_id"]),
            "operation_id": str(inst["operation_id"]),
            "template_id": str(inst["template_id"]),
            "template_revision": str(inst["template_revision"]),
            "template_content_digest": inst["template_content_digest"],
            "frozen_rule_versions": dict(inst["frozen_rule_versions"]),
            "subject_kind": inst["subject_kind"],
            "subject_id": str(inst["subject_id"]),
            "subject_version": str(inst["subject_version"]),
            "status": inst["status"],
            "current_step_id": inst["current_step_id"],
            "step_generation": inst["step_generation"],
            "version": str(inst["version"]),
            "terminal_outcome": inst["terminal_outcome"],
            "resume_step_id": inst["resume_step_id"],
            "active_job_id": str(inst["active_job_id"]) if inst["active_job_id"] else None,
            "last_error_code": inst["last_error_code"],
            "failure_reason": inst["failure_reason"],
            "escalation_reason": inst["escalation_reason"],
            "cancel_reason": inst["cancel_reason"],
            "created_at": inst["created_at"].astimezone(UTC).isoformat(),
            "updated_at": inst["updated_at"].astimezone(UTC).isoformat(),
            "steps": [
                {
                    "id": str(s["id"]),
                    "step_generation": s["step_generation"],
                    "step_id": s["step_id"],
                    "step_kind": s["step_kind"],
                    "step_owner": s["step_owner"],
                    "status": s["status"],
                    "check_job_id": str(s["check_job_id"]) if s["check_job_id"] else None,
                    "required_evidence": list(s["required_evidence"]),
                    "evidence_refs": list(s["evidence_refs"]),
                    "assignee_account_id": str(s["assignee_account_id"])
                    if s["assignee_account_id"]
                    else None,
                    "human_token": str(s["human_token"]),
                    "decision_outcome": s["decision_outcome"],
                    "decision_reason": s["decision_reason"],
                    "entered_at": s["entered_at"].astimezone(UTC).isoformat(),
                    "completed_at": s["completed_at"].astimezone(UTC).isoformat()
                    if s["completed_at"]
                    else None,
                }
                for s in steps
            ],
            "allowed_actions": actions,
        }

    def _public_event(self, ev: dict) -> dict:
        return {
            "id": str(ev["id"]),
            "seq": ev["seq"],
            "instance_id": str(ev["instance_id"]),
            "step_generation": ev["step_generation"],
            "from_status": ev["from_status"],
            "to_status": ev["to_status"],
            "event_type": ev["event_type"],
            "step_id": ev["step_id"],
            "actor_account_id": str(ev["actor_account_id"]) if ev["actor_account_id"] else None,
            "job_id": str(ev["job_id"]) if ev["job_id"] else None,
            "dedupe_key": ev["dedupe_key"],
            "request_id": str(ev["request_id"]),
            "detail": dict(ev["detail"]),
            "occurred_at": ev["occurred_at"].astimezone(UTC).isoformat(),
        }

    def create(
        self,
        token: str | None,
        project_id: UUID,
        command: CreateInstanceCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._parse_key(key)
        self._require_jobs()
        key_digest = _digest_key(self.auth.rate_key, key)
        content = command.model_dump(mode="json")
        fingerprint = hashlib.sha256(canonical(["create", str(project_id), content])).hexdigest()
        req = _CreateWrite(
            template_id=command.template_id,
            subject_kind=command.subject_kind,
            subject_id=command.subject_id,
            key_digest=key_digest,
            fingerprint=fingerprint,
        )
        result = None
        with self.auth_svc.command(
            token,
            project_id,
            "sop-instance-create",
            ResourceRef("sop_template", command.template_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            if authorized.lookup.operation_id is not None:
                prior = repo.find_instance_by_operation(
                    conn, ns, authorized.lookup.operation_id, lock=True
                )
                if prior["input_digest"] != fingerprint:
                    raise AuthError("SOP_INSTANCE_IDEMPOTENCY_CONFLICT", 409)
                authorized.recheck()
                result = self._public_instance(conn, ns, dict(prior))
            else:
                instance_id = uuid4()
                revision = self.sop_service.bind_instance(
                    conn, project_id, command.template_id, instance_id
                )
                tmpl = row(
                    conn,
                    f"SELECT definition, content_digest FROM {ns}.sop_template_definitions "
                    "WHERE project_id=:p AND template_id=:t AND revision=:r",
                    {"p": project_id, "t": command.template_id, "r": revision},
                )
                if not tmpl:
                    raise AuthError("RESOURCE_UNAVAILABLE", 404)
                parsed_def, steps_by_id = self._steps_map(tmpl["definition"])
                start_step = steps_by_id[parsed_def.start]
                rule_versions = {
                    "sop_contract": "T085-v1",
                    "runtime_contract": "T087-v1",
                    "branch_evaluator": RULE_VERSION,
                    "authorization_policy": POLICY_VERSION,
                    "template_revision": str(revision),
                    "content_digest": tmpl["content_digest"],
                }
                init_status, init_outcome, resume_at = self._status_for_step(start_step)
                now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
                op_id = uuid4()
                refs = [e.model_dump(mode="json") for e in command.evidence_refs]
                first_job = self._enqueue_entry_check(
                    conn,
                    decision,
                    project_id,
                    instance_id,
                    1,
                    1,
                    start_step,
                    tmpl["definition"],
                    refs,
                    command.facts,
                    request_id,
                )
                conn.execute(
                    text(
                        f"INSERT INTO {ns}.sop_instances ("
                        "id, project_id, operation_id, template_id, template_revision, "
                        "template_content_digest, frozen_definition, frozen_rule_versions, "
                        "subject_kind, subject_id, subject_version, status, current_step_id, "
                        "step_generation, version, terminal_outcome, resume_step_id, "
                        "created_by_account_id, created_by_actor_id, key_digest, input_digest, "
                        "created_at, updated_at, active_job_id"
                        ") VALUES ("
                        ":id, :p, :op, :tid, :rev, :cdig, CAST(:fdef AS jsonb), CAST(:fver AS jsonb), "
                        ":sk, :sid, :sver, :st, :csid, 1, 1, :tout, :res, :acc, :actor, :kd, :fp, :now, :now, :job"
                        ")"
                    ),
                    {
                        "id": instance_id,
                        "p": project_id,
                        "op": op_id,
                        "job": first_job,
                        "tid": command.template_id,
                        "rev": revision,
                        "cdig": tmpl["content_digest"],
                        "fdef": json.dumps(tmpl["definition"], ensure_ascii=False),
                        "fver": json.dumps(rule_versions, ensure_ascii=False),
                        "sk": command.subject_kind,
                        "sid": command.subject_id,
                        "sver": int(command.subject_version),
                        "st": init_status,
                        "csid": start_step.id,
                        "tout": init_outcome,
                        "res": resume_at,
                        "acc": decision.principal.account_id,
                        "actor": decision.principal.actor_subject_id,
                        "kd": key_digest,
                        "fp": fingerprint,
                        "now": now,
                    },
                )
                repo.insert_step(
                    conn,
                    ns,
                    project_id=project_id,
                    instance_id=instance_id,
                    step_generation=1,
                    step_id=start_step.id,
                    step_kind=start_step.kind,
                    step_owner=start_step.owner,
                    status="waiting_human" if init_status == "waiting_human" else "running",
                    required_evidence=start_step.required_evidence,
                    deadline_hours=start_step.deadline_hours,
                    evidence_refs=refs,
                    check_job_id=first_job,
                    actor_account_id=decision.principal.account_id,
                )
                repo.append_event(
                    conn,
                    ns,
                    project_id=project_id,
                    instance_id=instance_id,
                    step_generation=1,
                    from_status=None,
                    to_status=init_status,
                    event_type="created",
                    step_id=start_step.id,
                    actor_account_id=decision.principal.account_id,
                    job_id=None,
                    key_digest=key_digest,
                    fingerprint=fingerprint,
                    dedupe_key=f"create:{instance_id}",
                    request_id=request_id,
                    detail={"template_revision": str(revision), "reason": command.reason},
                )
                created = dict(repo.find_instance(conn, ns, project_id, instance_id))
                result = self._public_instance(conn, ns, created)
        return result

    def listing(
        self,
        token: str | None,
        project_id: UUID,
        *,
        limit: int = 50,
        cursor: str | None = None,
        status: str | None = None,
        template_id: UUID | None = None,
        request_id: UUID | None = None,
    ) -> dict:
        if status is not None and status not in INSTANCE_STATUSES:
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        with self.auth_svc.resources(
            token,
            project_id,
            "sop.template.read",
            (ResourceRef("sop_instance_collection", project_id),),
            request_id=request_id,
        ) as (conn, decisions):
            decision = decisions[0]
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            after = None
            if cursor is not None:
                try:
                    raw = base64.urlsafe_b64decode(cursor).decode()
                    ts, iid, _sig = raw.rsplit(":", 2)
                    dt = datetime.fromisoformat(ts).astimezone(UTC)
                    uid = UUID(iid)
                    expected = self._encode_cursor(dt, uid)
                    if not hmac.compare_digest(cursor, expected):
                        raise ValueError
                    after = (dt, uid)
                except (ValueError, UnicodeError):
                    raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None
            clauses = ["project_id=:p"]
            params = {"p": project_id, "lim": limit + 1}
            if status is not None:
                clauses.append("status=:st")
                params["st"] = status
            if template_id is not None:
                clauses.append("template_id=:tid")
                params["tid"] = template_id
            if after is not None:
                clauses.append("(updated_at < :uts OR (updated_at = :uts AND id < :uid))")
                params["uts"] = after[0]
                params["uid"] = after[1]
            rows = (
                conn.execute(
                    text(
                        f"SELECT * FROM {ns}.sop_instances WHERE "
                        + " AND ".join(clauses)
                        + " ORDER BY updated_at DESC, id DESC LIMIT :lim"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            page = rows[:limit]
            inputs = self.auth_svc._lock_inputs(conn, decision.principal, decision.project)
            try:
                self.auth_svc._evaluate(
                    decision.principal,
                    decision.project,
                    decision.resource,
                    "sop.draft",
                    inputs,
                    decision.evaluated_at,
                )
                can_create = decision.principal.subject_kind == "person"
            except AuthError as exc:
                if exc.status != 403:
                    raise
                can_create = False
            return {
                "can_create": can_create,
                "items": [self._public_instance(conn, ns, dict(r)) for r in page],
                "next_cursor": self._encode_cursor(page[-1]["updated_at"], page[-1]["id"])
                if len(rows) > limit
                else None,
                "evaluated_at": decision.evaluated_at.astimezone(UTC).isoformat(),
            }

    def _encode_cursor(self, ts: datetime, instance_id: UUID) -> str:
        payload = f"{ts.astimezone(UTC).isoformat()}:{instance_id}"
        sig = hmac.digest(
            self.auth.rate_key, b"citong-sop-runtime-cursor-v1\0" + payload.encode(), "sha256"
        ).hex()
        return base64.urlsafe_b64encode(f"{payload}:{sig}".encode()).decode()

    def detail(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        *,
        request_id: UUID | None = None,
    ) -> dict:
        with self.auth_svc.resources(
            token,
            project_id,
            "sop.template.read",
            (ResourceRef("sop_instance", instance_id),),
            request_id=request_id,
        ) as (conn, _):
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            inst = repo.find_instance(conn, ns, project_id, instance_id)
            if inst is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            return self._public_instance(conn, ns, dict(inst))

    def events(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        *,
        request_id: UUID | None = None,
    ) -> dict:
        with self.auth_svc.resources(
            token,
            project_id,
            "sop.template.read",
            (ResourceRef("sop_instance", instance_id),),
            request_id=request_id,
        ) as (conn, decisions):
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            inst = repo.find_instance(conn, ns, project_id, instance_id)
            if inst is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            rows = repo.list_events(conn, ns, project_id, instance_id)
            return {
                "instance_id": str(instance_id),
                "items": [self._public_event(dict(r)) for r in rows],
                "evaluated_at": decisions[0].evaluated_at.astimezone(UTC).isoformat(),
            }

    def rule_replays(self, token, project_id, instance_id, *, request_id):
        with self.auth_svc.resources(
            token,
            project_id,
            "sop.template.read",
            (ResourceRef("sop_instance", instance_id),),
            request_id=request_id,
        ) as (conn, decisions):
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            inst = repo.find_instance(conn, ns, project_id, instance_id)
            if inst is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            _, graph = self._steps_map(inst["frozen_definition"])
            steps = {
                s["step_generation"]: s for s in repo.list_steps(conn, ns, project_id, instance_id)
            }
            items = []
            for ev in repo.list_events(conn, ns, project_id, instance_id):
                previous = steps.get(ev["step_generation"] - 1)
                trace = ev["detail"].get("rule_trace")
                if not previous or not (
                    trace
                    or any(
                        k in ev["detail"]
                        for k in ("evaluated_facts", "from_step_id", "reviewed_step_id")
                    )
                ):
                    continue
                facts = trace["facts"] if trace else previous["submitted_facts"]
                refs = trace["evidence_refs"] if trace else previous["evidence_refs"]
                version = trace["rule_version"] if trace else None
                replay = None
                verdict = "historical" if not trace else "unsupported"
                if version == RULE_VERSION:
                    step = graph[previous["step_id"]]
                    replay_facts = (
                        self._evaluate_check_step(step, ev["detail"]["input_facts"], refs)
                        if step.kind == "check"
                        else facts
                    )
                    replay = rule_trace(step, replay_facts, refs)
                    verdict = (
                        "matched"
                        if replay == trace and replay["target"] == ev["step_id"]
                        else "different"
                    )
                items.append(
                    {
                        "event_id": ev["id"],
                        "generation": previous["step_generation"],
                        "from_step_id": previous["step_id"],
                        "recorded_target": ev["step_id"],
                        "replayed_target": replay["target"] if replay else None,
                        "verdict": verdict,
                        "rule_version": version,
                        "facts": facts or {},
                        "input_facts": ev["detail"].get("input_facts", facts or {}),
                        "evidence_refs": refs,
                        "edge_index": trace["edge_index"] if trace else None,
                        "predicate": trace["predicate"] if trace else None,
                    }
                )
            decision = decisions[0]
            inputs = self.auth_svc._lock_inputs(conn, decision.principal, decision.project)
            current = steps[inst["step_generation"]]
            allowed = []
            for op in self._public_instance(conn, ns, dict(inst))["allowed_actions"]:
                action = self.auth_svc.command_policies["sop-instance-" + op].action
                try:
                    self.auth_svc._evaluate(
                        decision.principal,
                        decision.project,
                        decision.resource,
                        action,
                        inputs,
                        decision.evaluated_at,
                    )
                except AuthError as exc:
                    if exc.status == 403:
                        continue
                    raise
                other_assignee = current["assignee_account_id"] not in (
                    None,
                    decision.principal.account_id,
                )
                if other_assignee and (
                    op == "human_sign"
                    or (
                        op in {"human_pause", "human_escalate"}
                        and "PROJECT_MANAGER" not in decision.project.roles
                    )
                ):
                    continue
                allowed.append(op)
            return {
                "project_id": project_id,
                "instance_id": instance_id,
                "instance_version": str(inst["version"]),
                "template_revision": str(inst["template_revision"]),
                "template_content_digest": inst["template_content_digest"],
                "definition": inst["frozen_definition"],
                "available_actions": allowed,
                "items": items,
            }

    def _record_command_key(
        self,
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
                ") VALUES (:id, :p, :inst, :acc, :actor, :act, :kd, :fp, :ev)"
            ),
            {
                "id": uuid4(),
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

    def _replay_command_if_present(
        self, conn, ns: str, authorized, fingerprint: str, project_id: UUID, instance_id: UUID
    ) -> dict | None:
        if authorized.lookup.operation_id is None:
            return None
        cmd = row(
            conn,
            f"SELECT * FROM {ns}.sop_instance_command_keys WHERE id=:id",
            {"id": authorized.lookup.operation_id},
        )
        if cmd["fingerprint"] != fingerprint:
            raise AuthError("SOP_INSTANCE_IDEMPOTENCY_CONFLICT", 409)
        authorized.recheck()
        inst = repo.find_instance(conn, ns, project_id, instance_id)
        return self._public_instance(conn, ns, dict(inst))

    def advance(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command: AdvanceInstanceCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._parse_key(key)
        jobs_svc = self._require_jobs()
        key_digest = _digest_key(self.auth.rate_key, f"advance:{instance_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {
                    "op": "advance",
                    "instance_id": str(instance_id),
                    "cmd": command.model_dump(mode="json"),
                }
            )
        ).hexdigest()
        req = _ActionWrite(action="advance", key_digest=key_digest, fingerprint=fingerprint)
        result = None
        should_flush = False
        with self.auth_svc.command(
            token,
            project_id,
            "sop-instance-advance",
            ResourceRef("sop_instance", instance_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            replayed = self._replay_command_if_present(
                conn, ns, authorized, fingerprint, project_id, instance_id
            )
            if replayed is not None:
                return replayed
            if command.dedupe_key:
                prior_ev = repo.find_event_by_dedupe(
                    conn, ns, project_id, instance_id, command.dedupe_key
                )
                if prior_ev is not None:
                    if prior_ev["fingerprint"] != fingerprint:
                        raise AuthError("SOP_INSTANCE_IDEMPOTENCY_CONFLICT", 409)
                    authorized.recheck()
                    inst = repo.find_instance(conn, ns, project_id, instance_id)
                    return self._public_instance(conn, ns, dict(inst))
            inst = repo.find_instance(conn, ns, project_id, instance_id, lock=True)
            if inst is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if inst["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if inst["status"] != "running":
                raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
            cur_step_row = repo.find_step(
                conn, ns, project_id, instance_id, inst["step_generation"], lock=True
            )
            if cur_step_row["step_kind"] != "work":
                raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
            _, steps_by_id = self._steps_map(inst["frozen_definition"])
            cur_step_model = steps_by_id[inst["current_step_id"]]
            ev_refs = [e.model_dump(mode="json") for e in command.evidence_refs]
            facts = {str(k): str(v) for k, v in command.facts.items()}
            next_id = self._next_step_id(cur_step_model, facts)
            next_model = steps_by_id[next_id]
            self._validate_step_evidence(cur_step_model, ev_refs, next_model)
            now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
            conn.execute(
                text(
                    f"UPDATE {ns}.sop_instance_steps SET "
                    "status='completed', submitted_facts=CAST(:facts AS jsonb), "
                    "evidence_refs=CAST(:refs AS jsonb), actor_account_id=:acc, "
                    "decision_reason=:reason, completed_at=:now WHERE id=:sid"
                ),
                {
                    "facts": json.dumps(facts, ensure_ascii=False),
                    "refs": json.dumps(ev_refs, ensure_ascii=False),
                    "acc": decision.principal.account_id,
                    "reason": command.reason,
                    "now": now,
                    "sid": cur_step_row["id"],
                },
            )
            new_gen = inst["step_generation"] + 1
            new_ver = inst["version"] + 1
            next_status, outcome, resume_step_id = self._status_for_step(next_model)
            new_job_id = None
            if next_model.kind == "check":
                new_job_id = self._enqueue_check_job(
                    conn,
                    project_id=project_id,
                    instance_id=instance_id,
                    inst_version=new_ver,
                    step_generation=new_gen,
                    step_model=next_model,
                    frozen_definition=inst["frozen_definition"],
                    evidence_refs=ev_refs,
                    facts=facts,
                    initiator_account_id=decision.principal.account_id,
                    initiator_actor_id=decision.principal.actor_subject_id,
                    initiator_membership_id=decision.project.membership_id,
                    authorization_version=decision.project.authorization_version,
                    authorization_input_ids=list(decision.input_record_ids),
                    request_id=request_id,
                    correlation_id=request_id,
                )
                should_flush = True
            next_step_status = (
                "waiting_human"
                if next_status == "waiting_human"
                else ("completed" if next_model.kind == "end" else "running")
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
                status=next_step_status,
                required_evidence=next_model.required_evidence,
                deadline_hours=next_model.deadline_hours,
                check_job_id=new_job_id,
                evidence_refs=ev_refs,
                decision_outcome=outcome,
                completed=(next_model.kind == "end"),
            )
            conn.execute(
                text(
                    f"UPDATE {ns}.sop_instances SET "
                    "status=:st, current_step_id=:csid, step_generation=:sgen, version=:ver, "
                    "terminal_outcome=:tout, resume_step_id=:res, active_job_id=:ajob, "
                    "updated_at=:now WHERE id=:id"
                ),
                {
                    "st": next_status,
                    "csid": next_model.id,
                    "sgen": new_gen,
                    "ver": new_ver,
                    "tout": outcome,
                    "res": resume_step_id,
                    "ajob": new_job_id,
                    "now": now,
                    "id": instance_id,
                },
            )
            ev_type = (
                "job_dispatched"
                if new_job_id is not None
                else (
                    "step_blocked"
                    if outcome == "blocked"
                    else (
                        "step_returned"
                        if outcome == "returned"
                        else ("step_escalated" if outcome == "escalated" else "step_entered")
                    )
                )
            )
            ev_id = repo.append_event(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                step_generation=new_gen,
                from_status=inst["status"],
                to_status=next_status,
                event_type=ev_type,
                step_id=next_model.id,
                actor_account_id=decision.principal.account_id,
                job_id=new_job_id,
                key_digest=key_digest,
                fingerprint=fingerprint,
                dedupe_key=command.dedupe_key,
                request_id=request_id,
                detail={
                    "from_step_id": cur_step_model.id,
                    "next_step_id": next_model.id,
                    "rule_trace": rule_trace(cur_step_model, facts, ev_refs),
                    "reason": command.reason,
                },
            )
            self._record_command_key(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                decision=decision,
                action="advance",
                key_digest=key_digest,
                fingerprint=fingerprint,
                event_id=ev_id,
            )
            updated = dict(repo.find_instance(conn, ns, project_id, instance_id))
            result = self._public_instance(conn, ns, updated)
        if should_flush:
            jobs_svc.flush_outbox(strict=False)
        return result

    def _cancel_active_job(
        self, conn, *, job_id: UUID | None, actor_account_id: UUID, request_id: UUID, reason: str
    ) -> None:
        if job_id is None:
            return
        jobs_svc = self._require_jobs()
        current = job_repo.find_job_by_id(conn, jobs_svc.ns, job_id, lock=True)
        if current is None or current["status"] not in {"queued", "running"}:
            return
        now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
        new_ver = current["version"] + 1
        new_fence = current["fencing_token"] + 1
        new_cgen = current["cancel_generation"] + 1
        if current["last_attempt_id"]:
            conn.execute(
                text(
                    f"UPDATE {jobs_svc.ns}.background_job_attempts SET "
                    "status='stale_rejected', error_code='JOB_CANCELLED', finished_at=:now "
                    "WHERE id=:att AND status='running'"
                ),
                {"now": now, "att": current["last_attempt_id"]},
            )
        conn.execute(
            text(
                f"UPDATE {jobs_svc.ns}.background_jobs SET "
                "status='cancelled', version=:ver, fencing_token=:fence, cancel_generation=:cgen, "
                "lease_id=NULL, lease_until=NULL, claimed_by_worker=NULL, "
                "cancelled_at=:now, cancelled_by_account_id=:acc, cancel_reason=:reason, updated_at=:now "
                "WHERE id=:id"
            ),
            {
                "ver": new_ver,
                "fence": new_fence,
                "cgen": new_cgen,
                "now": now,
                "acc": actor_account_id,
                "reason": reason,
                "id": job_id,
            },
        )
        job_repo.append_job_event(
            conn,
            jobs_svc.ns,
            project_id=current["project_id"],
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
            actor_account_id=actor_account_id,
            reason_code="JOB_CANCELLED",
            detail={"source": "sop_instance_control", "cancel_generation": new_cgen},
        )

    def resume(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command: InstanceActionCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._parse_key(key)
        jobs_svc = self._require_jobs()
        key_digest = _digest_key(self.auth.rate_key, f"resume:{instance_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {
                    "op": "resume",
                    "instance_id": str(instance_id),
                    "cmd": command.model_dump(mode="json"),
                }
            )
        ).hexdigest()
        req = _ActionWrite(action="resume", key_digest=key_digest, fingerprint=fingerprint)
        result = None
        should_flush = False
        with self.auth_svc.command(
            token,
            project_id,
            "sop-instance-resume",
            ResourceRef("sop_instance", instance_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            replayed = self._replay_command_if_present(
                conn, ns, authorized, fingerprint, project_id, instance_id
            )
            if replayed is not None:
                return replayed
            inst = repo.find_instance(conn, ns, project_id, instance_id, lock=True)
            if inst is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if inst["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if inst["status"] != "paused" or not inst["resume_step_id"]:
                raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
            _, steps_by_id = self._steps_map(inst["frozen_definition"])
            target_step = steps_by_id[inst["resume_step_id"]]
            new_gen = inst["step_generation"] + 1
            new_ver = inst["version"] + 1
            next_status, outcome, resume_at = self._status_for_step(target_step)
            prior_steps = repo.list_steps(conn, ns, project_id, instance_id)
            prior_refs = []
            for ps in reversed(prior_steps):
                if ps["evidence_refs"]:
                    prior_refs = list(ps["evidence_refs"])
                    break
            prior_assignee = None
            if target_step.kind == "expert_review":
                for ps in reversed(prior_steps):
                    if ps["step_id"] == target_step.id and ps["assignee_account_id"] is not None:
                        prior_assignee = ps["assignee_account_id"]
                        break
            new_job_id = None
            if target_step.kind == "check":
                new_job_id = self._enqueue_check_job(
                    conn,
                    project_id=project_id,
                    instance_id=instance_id,
                    inst_version=new_ver,
                    step_generation=new_gen,
                    step_model=target_step,
                    frozen_definition=inst["frozen_definition"],
                    evidence_refs=prior_refs,
                    facts={},
                    initiator_account_id=decision.principal.account_id,
                    initiator_actor_id=decision.principal.actor_subject_id,
                    initiator_membership_id=decision.project.membership_id,
                    authorization_version=decision.project.authorization_version,
                    authorization_input_ids=list(decision.input_record_ids),
                    request_id=request_id,
                    correlation_id=request_id,
                )
                should_flush = True
            now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
            repo.insert_step(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                step_generation=new_gen,
                step_id=target_step.id,
                step_kind=target_step.kind,
                step_owner=target_step.owner,
                status="waiting_human" if next_status == "waiting_human" else "running",
                required_evidence=target_step.required_evidence,
                deadline_hours=target_step.deadline_hours,
                check_job_id=new_job_id,
                evidence_refs=prior_refs,
                assignee_account_id=prior_assignee,
            )
            conn.execute(
                text(
                    f"UPDATE {ns}.sop_instances SET "
                    "status=:st, current_step_id=:csid, step_generation=:sgen, version=:ver, "
                    "terminal_outcome=:tout, resume_step_id=:res, active_job_id=:ajob, updated_at=:now "
                    "WHERE id=:id"
                ),
                {
                    "st": next_status,
                    "csid": target_step.id,
                    "sgen": new_gen,
                    "ver": new_ver,
                    "tout": outcome,
                    "res": resume_at,
                    "ajob": new_job_id,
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
                from_status=inst["status"],
                to_status=next_status,
                event_type="step_resumed",
                step_id=target_step.id,
                actor_account_id=decision.principal.account_id,
                job_id=new_job_id,
                key_digest=key_digest,
                fingerprint=fingerprint,
                dedupe_key=None,
                request_id=request_id,
                detail={"resumed_to_step": target_step.id, "reason": command.reason},
            )
            self._record_command_key(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                decision=decision,
                action="resume",
                key_digest=key_digest,
                fingerprint=fingerprint,
                event_id=ev_id,
            )
            updated = dict(repo.find_instance(conn, ns, project_id, instance_id))
            result = self._public_instance(conn, ns, updated)
        if should_flush:
            jobs_svc.flush_outbox(strict=False)
        return result

    def retry(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command: InstanceActionCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._parse_key(key)
        jobs_svc = self._require_jobs()
        key_digest = _digest_key(self.auth.rate_key, f"retry:{instance_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {
                    "op": "retry",
                    "instance_id": str(instance_id),
                    "cmd": command.model_dump(mode="json"),
                }
            )
        ).hexdigest()
        req = _ActionWrite(action="retry", key_digest=key_digest, fingerprint=fingerprint)
        result = None
        with self.auth_svc.command(
            token,
            project_id,
            "sop-instance-retry",
            ResourceRef("sop_instance", instance_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            replayed = self._replay_command_if_present(
                conn, ns, authorized, fingerprint, project_id, instance_id
            )
            if replayed is not None:
                return replayed
            inst = repo.find_instance(conn, ns, project_id, instance_id, lock=True)
            if inst is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if inst["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if inst["status"] != "failed":
                raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
            failed_step = repo.find_step(
                conn, ns, project_id, instance_id, inst["step_generation"], lock=True
            )
            if failed_step["step_kind"] != "check":
                raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
            _, steps_by_id = self._steps_map(inst["frozen_definition"])
            step_model = steps_by_id[failed_step["step_id"]]
            new_gen = inst["step_generation"] + 1
            new_ver = inst["version"] + 1
            new_job_id = self._enqueue_check_job(
                conn,
                project_id=project_id,
                instance_id=instance_id,
                inst_version=new_ver,
                step_generation=new_gen,
                step_model=step_model,
                frozen_definition=inst["frozen_definition"],
                evidence_refs=list(failed_step["evidence_refs"]),
                facts=dict(failed_step["submitted_facts"] or {}),
                initiator_account_id=decision.principal.account_id,
                initiator_actor_id=decision.principal.actor_subject_id,
                initiator_membership_id=decision.project.membership_id,
                authorization_version=decision.project.authorization_version,
                authorization_input_ids=list(decision.input_record_ids),
                request_id=request_id,
                correlation_id=request_id,
            )
            now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
            repo.insert_step(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                step_generation=new_gen,
                step_id=step_model.id,
                step_kind=step_model.kind,
                step_owner=step_model.owner,
                status="running",
                required_evidence=step_model.required_evidence,
                deadline_hours=step_model.deadline_hours,
                check_job_id=new_job_id,
                evidence_refs=list(failed_step["evidence_refs"]),
            )
            conn.execute(
                text(
                    f"UPDATE {ns}.sop_instances SET "
                    "status='running', step_generation=:sgen, version=:ver, active_job_id=:ajob, "
                    "last_error_code=NULL, failure_reason=NULL, updated_at=:now WHERE id=:id"
                ),
                {
                    "sgen": new_gen,
                    "ver": new_ver,
                    "ajob": new_job_id,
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
                from_status="failed",
                to_status="running",
                event_type="step_retried",
                step_id=step_model.id,
                actor_account_id=decision.principal.account_id,
                job_id=new_job_id,
                key_digest=key_digest,
                fingerprint=fingerprint,
                dedupe_key=None,
                request_id=request_id,
                detail={"reason": command.reason},
            )
            self._record_command_key(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                decision=decision,
                action="retry",
                key_digest=key_digest,
                fingerprint=fingerprint,
                event_id=ev_id,
            )
            updated = dict(repo.find_instance(conn, ns, project_id, instance_id))
            result = self._public_instance(conn, ns, updated)
        jobs_svc.flush_outbox(strict=False)
        return result

    def escalate(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command: EscalateInstanceCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._parse_key(key)
        key_digest = _digest_key(self.auth.rate_key, f"escalate:{instance_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {
                    "op": "escalate",
                    "instance_id": str(instance_id),
                    "cmd": command.model_dump(mode="json"),
                }
            )
        ).hexdigest()
        req = _ActionWrite(action="escalate", key_digest=key_digest, fingerprint=fingerprint)
        with self.auth_svc.command(
            token,
            project_id,
            "sop-instance-escalate",
            ResourceRef("sop_instance", instance_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            replayed = self._replay_command_if_present(
                conn, ns, authorized, fingerprint, project_id, instance_id
            )
            if replayed is not None:
                return replayed
            peek = repo.find_instance(conn, ns, project_id, instance_id, lock=False)
            if peek is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            self._cancel_active_job(
                conn,
                job_id=peek["active_job_id"],
                actor_account_id=decision.principal.account_id,
                request_id=request_id,
                reason=command.reason,
            )
            inst = repo.find_instance(conn, ns, project_id, instance_id, lock=True)
            if inst["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if inst["status"] not in {"running", "waiting_human", "paused", "failed"}:
                raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
            now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
            new_ver = inst["version"] + 1
            conn.execute(
                text(
                    f"UPDATE {ns}.sop_instance_steps SET "
                    "status='escalated', decision_outcome=:code, decision_reason=:reason, completed_at=:now "
                    "WHERE project_id=:p AND instance_id=:i AND step_generation=:g AND completed_at IS NULL"
                ),
                {
                    "code": command.escalation_code,
                    "reason": command.reason,
                    "now": now,
                    "p": project_id,
                    "i": instance_id,
                    "g": inst["step_generation"],
                },
            )
            conn.execute(
                text(
                    f"UPDATE {ns}.sop_instances SET "
                    "status='escalated', version=:ver, terminal_outcome='escalated', "
                    "active_job_id=NULL, escalation_reason=:reason, updated_at=:now WHERE id=:id"
                ),
                {"ver": new_ver, "reason": command.reason, "now": now, "id": instance_id},
            )
            ev_id = repo.append_event(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                step_generation=inst["step_generation"],
                from_status=inst["status"],
                to_status="escalated",
                event_type="step_escalated",
                step_id=inst["current_step_id"],
                actor_account_id=decision.principal.account_id,
                job_id=peek["active_job_id"],
                key_digest=key_digest,
                fingerprint=fingerprint,
                dedupe_key=None,
                request_id=request_id,
                detail={"escalation_code": command.escalation_code, "reason": command.reason},
            )
            self._record_command_key(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                decision=decision,
                action="escalate",
                key_digest=key_digest,
                fingerprint=fingerprint,
                event_id=ev_id,
            )
            updated = dict(repo.find_instance(conn, ns, project_id, instance_id))
            return self._public_instance(conn, ns, updated)

    def cancel(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command: InstanceActionCommand,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        self._parse_key(key)
        key_digest = _digest_key(self.auth.rate_key, f"cancel:{instance_id}:{key}")
        fingerprint = hashlib.sha256(
            canonical(
                {
                    "op": "cancel",
                    "instance_id": str(instance_id),
                    "cmd": command.model_dump(mode="json"),
                }
            )
        ).hexdigest()
        req = _ActionWrite(action="cancel", key_digest=key_digest, fingerprint=fingerprint)
        with self.auth_svc.command(
            token,
            project_id,
            "sop-instance-cancel",
            ResourceRef("sop_instance", instance_id),
            req,
            request_id=request_id,
        ) as (conn, authorized):
            decision = authorized.decisions[0]
            if decision.principal.subject_kind != "person":
                raise AuthError("AUTH_FORBIDDEN", 403)
            ns = repo.ensure_sop_runtime_schema(conn, self.schema)
            replayed = self._replay_command_if_present(
                conn, ns, authorized, fingerprint, project_id, instance_id
            )
            if replayed is not None:
                return replayed
            peek = repo.find_instance(conn, ns, project_id, instance_id, lock=False)
            if peek is None:
                raise AuthError("RESOURCE_UNAVAILABLE", 404)
            if peek["status"] not in {"running", "waiting_human", "paused", "failed"}:
                if peek["version"] != int(command.expected_version):
                    raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
                raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
            self._cancel_active_job(
                conn,
                job_id=peek["active_job_id"],
                actor_account_id=decision.principal.account_id,
                request_id=request_id,
                reason=command.reason,
            )
            inst = repo.find_instance(conn, ns, project_id, instance_id, lock=True)
            if inst["version"] != int(command.expected_version):
                raise AuthError("RESOURCE_VERSION_CONFLICT", 409)
            if inst["status"] not in {"running", "waiting_human", "paused", "failed"}:
                raise AuthError("SOP_INSTANCE_STATE_CONFLICT", 409)
            now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
            new_ver = inst["version"] + 1
            conn.execute(
                text(
                    f"UPDATE {ns}.sop_instance_steps SET "
                    "status='cancelled', decision_reason=:reason, completed_at=:now "
                    "WHERE project_id=:p AND instance_id=:i AND step_generation=:g AND completed_at IS NULL"
                ),
                {
                    "reason": command.reason,
                    "now": now,
                    "p": project_id,
                    "i": instance_id,
                    "g": inst["step_generation"],
                },
            )
            conn.execute(
                text(
                    f"UPDATE {ns}.sop_instances SET "
                    "status='cancelled', version=:ver, active_job_id=NULL, "
                    "cancel_reason=:reason, updated_at=:now WHERE id=:id"
                ),
                {"ver": new_ver, "reason": command.reason, "now": now, "id": instance_id},
            )
            ev_id = repo.append_event(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                step_generation=inst["step_generation"],
                from_status=inst["status"],
                to_status="cancelled",
                event_type="cancelled",
                step_id=inst["current_step_id"],
                actor_account_id=decision.principal.account_id,
                job_id=peek["active_job_id"],
                key_digest=key_digest,
                fingerprint=fingerprint,
                dedupe_key=None,
                request_id=request_id,
                detail={"reason": command.reason},
            )
            self._record_command_key(
                conn,
                ns,
                project_id=project_id,
                instance_id=instance_id,
                decision=decision,
                action="cancel",
                key_digest=key_digest,
                fingerprint=fingerprint,
                event_id=ev_id,
            )
            updated = dict(repo.find_instance(conn, ns, project_id, instance_id))
            return self._public_instance(conn, ns, updated)

    def human_todos(
        self,
        token: str | None,
        project_id: UUID,
        *,
        limit: int = 50,
        assignee_only: bool = False,
        overdue_only: bool = False,
        request_id: UUID | None = None,
    ) -> dict:
        from citong.modules.sop import runtime_human

        return runtime_human.human_todos(
            self,
            token,
            project_id,
            limit=limit,
            assignee_only=assignee_only,
            overdue_only=overdue_only,
            request_id=request_id,
        )

    def human_decisions(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        *,
        request_id: UUID | None = None,
    ) -> dict:
        from citong.modules.sop import runtime_human

        return runtime_human.human_decisions(
            self, token, project_id, instance_id, request_id=request_id
        )

    def human_reassign(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        from citong.modules.sop import runtime_human

        return runtime_human.human_reassign(
            self, token, project_id, instance_id, command, key=key, request_id=request_id
        )

    def human_pause(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        from citong.modules.sop import runtime_human

        return runtime_human.human_pause(
            self, token, project_id, instance_id, command, key=key, request_id=request_id
        )

    def human_supplement(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        from citong.modules.sop import runtime_human

        return runtime_human.human_supplement(
            self, token, project_id, instance_id, command, key=key, request_id=request_id
        )

    def human_sign(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        from citong.modules.sop import runtime_human

        return runtime_human.human_sign(
            self, token, project_id, instance_id, command, key=key, request_id=request_id
        )

    def human_escalate(
        self,
        token: str | None,
        project_id: UUID,
        instance_id: UUID,
        command,
        *,
        key: str,
        request_id: UUID,
    ) -> dict:
        from citong.modules.sop import runtime_human

        return runtime_human.human_escalate(
            self, token, project_id, instance_id, command, key=key, request_id=request_id
        )
