from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from citong.api.contracts import VersionString

SHA256 = Annotated[str, Field(strict=True, pattern=r"^[a-f0-9]{64}(?![\s\S])")]
EventType = Literal[
    "inspection.plan.created",
    "inspection.plan.revised",
    "inspection.started",
    "inspection.assigned",
    "inspection.cancelled",
    "inspection.submitted",
    "asset.created",
    "asset.revised",
    "asset.imported",
    "storage.cleanup.claimed",
    "storage.cleanup.completed",
    "upload.initialized",
    "upload.confirmed",
    "upload.cancelled",
    "upload.rejected",
    "idempotency.replayed",
    "request.attempt",
    "platform.security.denied",
]
Outcome = Literal["committed", "replayed", "denied", "conflict", "failed", "in_progress"]
ReasonCode = Literal[
    "CLEANUP_CLAIMED",
    "CLEANUP_COMPLETED",
    "ALLOWED",
    "CONFIRMED",
    "CANCELLED",
    "REPLAYED",
    "IN_PROGRESS",
    "AUTH_FORBIDDEN",
    "AUTH_SESSION_INVALID",
    "AUTH_CSRF_REJECTED",
    "AUTH_ORIGIN_REJECTED",
    "REQUEST_VALIDATION_FAILED",
    "RESOURCE_VERSION_CONFLICT",
    "RESOURCE_UNAVAILABLE",
    "AUTHORIZATION_CONTEXT_UNAVAILABLE",
    "AUTHORIZATION_ACTION_UNAVAILABLE",
    "AUTH_REQUEST_TOO_LARGE",
    "AUTH_CONTENT_TYPE_REJECTED",
    "AUTH_INVALID_CREDENTIALS",
    "AUTH_RATE_LIMITED",
    "AUTH_INTERNAL_ERROR",
    "AUTH_UNAVAILABLE",
    "STORAGE_UNAVAILABLE",
    "CONTENT_REJECTED",
    "HASH_MISMATCH",
    "INTENT_EXPIRED",
    "IDEMPOTENCY_CONFLICT",
    "INTERNAL_FAILURE",
    "MODEL_UNAVAILABLE",
]
ChangedField = Literal[
    "name",
    "parent",
    "location",
    "recapture_requirements",
    "state",
    "version",
    "evidence_id",
    "evidence_snapshot_id",
    "original_file_id",
    "derived_file_id",
    "storage_state",
    "privacy_status",
    "source_kind",
    "allowed_uses",
]
UploadState = Literal[
    "awaiting_review",
    "needs_supplement",
    "submitted",
    "draft",
    "active",
    "inactive",
    "archived",
    "receiving",
    "staged",
    "recoverable_failure",
    "initialized",
    "uploading",
    "uploaded",
    "validating",
    "confirmed",
    "cancelled",
    "rejected",
    "expired",
    "in_progress",
    "recovering",
    "succeeded",
    "failed",
]


class ClosedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, regex_engine="python-re")


class ChangeSummary(ClosedModel):
    changed_fields: tuple[ChangedField, ...] = Field(default=(), max_length=10)
    from_state: UploadState | None = None
    to_state: UploadState | None = None
    evidence_count: int = Field(default=0, ge=0, le=1000)


class SnapshotReference(ClosedModel):
    snapshot_id: UUID
    manifest_sha256: SHA256


class AuthorizationReferences(ClosedModel):
    membership_id: UUID | None = None
    authorization_version: VersionString | None = None
    policy_version: Literal["T005-v1"] | None = None
    input_record_ids: tuple[UUID, ...] = Field(default=(), max_length=100)


class BusinessEvent(ClosedModel):
    event_type: EventType
    request_id: UUID
    correlation_id: UUID
    project_id: UUID | None = None
    actor_subject_id: UUID | None = None
    actor_account_id: UUID | None = None
    actor_kind: Literal["person", "service", "unresolved"]
    initiator_account_id: UUID | None = None
    service_account_id: UUID | None = None
    action: Literal[
        "capture.execute",
        "asset.maintain",
        "unregistered",
        "inspection.plan.maintain",
        "inspection.start",
        "inspection.assign",
        "inspection.cancel",
        "observation.submit",
    ]
    object_kind: (
        Literal["upload", "asset", "asset_import", "inspection_plan", "inspection"] | None
    ) = None
    object_id: UUID | None = None
    before_version: VersionString | None = None
    after_version: VersionString | None = None
    expected_version: VersionString | None = None
    operation_id: UUID | None = None
    run_id: UUID | None = None
    attempt_id: UUID | None = None
    causation_event_id: UUID | None = None
    outcome: Outcome
    reason_code: ReasonCode
    change_summary: ChangeSummary = ChangeSummary()
    evidence_snapshot_refs: tuple[SnapshotReference, ...] = Field(default=(), max_length=20)
    authorization_context_refs: AuthorizationReferences = AuthorizationReferences()
    idempotency_key_digest: SHA256 | None = None
    idempotency_key_id: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,32}(?![\s\S])")] | None = (
        None
    )
    request_fingerprint: SHA256 | None = None
    fingerprint_version: Literal["T037-v1", "T040-v1", "T045-v1", "T047-v1"] | None = None

    @model_validator(mode="after")
    def valid_responsibility(self):
        outcomes = {
            "inspection.plan.created": {"committed"},
            "inspection.plan.revised": {"committed"},
            "inspection.started": {"committed"},
            "inspection.assigned": {"committed"},
            "inspection.cancelled": {"committed"},
            "inspection.submitted": {"committed"},
            "asset.created": {"committed"},
            "asset.revised": {"committed"},
            "asset.imported": {"committed"},
            "storage.cleanup.claimed": {"committed"},
            "storage.cleanup.completed": {"committed"},
            "upload.initialized": {"committed"},
            "upload.confirmed": {"committed"},
            "upload.cancelled": {"committed"},
            "upload.rejected": {"failed"},
            "idempotency.replayed": {"replayed"},
            "request.attempt": {"denied", "conflict", "failed", "in_progress"},
            "platform.security.denied": {"denied"},
        }
        if self.outcome not in outcomes[self.event_type]:
            raise ValueError("audit_event_outcome_mismatch")
        if self.event_type == "platform.security.denied":
            nullable = (
                "project_id",
                "actor_subject_id",
                "actor_account_id",
                "initiator_account_id",
                "service_account_id",
                "object_kind",
                "object_id",
                "before_version",
                "after_version",
                "expected_version",
                "operation_id",
                "run_id",
                "attempt_id",
                "causation_event_id",
                "idempotency_key_digest",
                "idempotency_key_id",
                "request_fingerprint",
                "fingerprint_version",
            )
            if (
                self.actor_kind != "unresolved"
                or self.action != "unregistered"
                or any(getattr(self, name) is not None for name in nullable)
                or self.change_summary != ChangeSummary()
                or self.evidence_snapshot_refs
                or self.authorization_context_refs != AuthorizationReferences()
            ):
                raise ValueError("unresolved_security_event_must_not_claim_business_identity")
        else:
            if (
                not all(
                    (
                        self.project_id,
                        self.actor_subject_id,
                        self.actor_account_id,
                        self.object_id,
                        self.operation_id,
                    )
                )
                or not (
                    (
                        self.object_kind == "upload"
                        and self.action == "capture.execute"
                        and not self.event_type.startswith(("asset.", "inspection."))
                    )
                    or (
                        self.object_kind == "asset"
                        and self.action == "asset.maintain"
                        and self.event_type
                        in {"asset.created", "asset.revised", "idempotency.replayed"}
                    )
                    or (
                        self.object_kind == "inspection_plan"
                        and self.action == "inspection.plan.maintain"
                        and self.event_type
                        in {
                            "inspection.plan.created",
                            "inspection.plan.revised",
                            "idempotency.replayed",
                        }
                    )
                    or (
                        self.object_kind == "inspection"
                        and self.event_type
                        in {
                            "inspection.start": {"inspection.started", "idempotency.replayed"},
                            "inspection.assign": {"inspection.assigned", "idempotency.replayed"},
                            "inspection.cancel": {"inspection.cancelled", "idempotency.replayed"},
                            "observation.submit": {"inspection.submitted", "idempotency.replayed"},
                        }.get(self.action, set())
                    )
                    or (
                        self.object_kind == "asset_import"
                        and self.action == "asset.maintain"
                        and self.event_type in {"asset.imported", "idempotency.replayed"}
                    )
                )
                or self.actor_kind == "unresolved"
            ):
                raise ValueError("authoritative_business_responsibility_required")
            refs = self.authorization_context_refs
            if not all((refs.membership_id, refs.authorization_version, refs.policy_version)):
                raise ValueError("actual_authorization_snapshot_required")
            if self.actor_kind == "person" and (
                self.initiator_account_id or self.service_account_id
            ):
                raise ValueError("human_event_must_not_claim_service_identity")
            if self.actor_kind == "service" and (
                self.initiator_account_id != self.actor_account_id
                or not self.service_account_id
                or self.service_account_id == self.actor_account_id
                or not self.run_id
                or not self.attempt_id
            ):
                raise ValueError("service_responsibility_chain_required")
        if (self.run_id is None) != (self.attempt_id is None):
            raise ValueError("run_and_attempt_must_pair")
        if (self.idempotency_key_digest is None) != (self.idempotency_key_id is None):
            raise ValueError("idempotency_digest_key_id_must_pair")
        if (self.request_fingerprint is None) != (self.fingerprint_version is None):
            raise ValueError("fingerprint_version_must_pair")
        if self.event_type == "idempotency.replayed" and not self.causation_event_id:
            raise ValueError("replay_requires_original_success_event")
        if self.outcome == "committed" and not self.after_version:
            raise ValueError("committed_event_requires_actual_version")
        if len(set(self.change_summary.changed_fields)) != len(self.change_summary.changed_fields):
            raise ValueError("duplicate_changed_field")
        if len(set(self.authorization_context_refs.input_record_ids)) != len(
            self.authorization_context_refs.input_record_ids
        ):
            raise ValueError("duplicate_authorization_reference")
        asset_fields = {"name", "parent", "location", "recapture_requirements"}
        asset_states = {"draft", "active", "inactive", "archived"}
        if self.action == "asset.maintain" and (
            self.actor_kind != "person"
            or self.fingerprint_version != "T045-v1"
            or not self.idempotency_key_digest
            or self.evidence_snapshot_refs
            or self.change_summary.evidence_count != 0
            or set(self.change_summary.changed_fields)
            - (asset_fields | {"state", "version", "source_kind"})
            or any(
                state is not None and state not in asset_states | {"succeeded"}
                for state in (self.change_summary.from_state, self.change_summary.to_state)
            )
        ):
            raise ValueError("asset_audit_domain_invalid")
        if self.action == "capture.execute" and (
            asset_fields.intersection(self.change_summary.changed_fields)
            or asset_states.intersection(
                (self.change_summary.from_state, self.change_summary.to_state)
            )
            or self.fingerprint_version in {"T045-v1", "T047-v1"}
            or {"submitted", "awaiting_review", "needs_supplement"}.intersection(
                (self.change_summary.from_state, self.change_summary.to_state)
            )
        ):
            raise ValueError("upload_audit_domain_invalid")
        if self.action in {
            "inspection.plan.maintain",
            "inspection.start",
            "inspection.assign",
            "inspection.cancel",
            "observation.submit",
        } and (
            self.actor_kind != "person"
            or self.fingerprint_version != "T047-v1"
            or not self.idempotency_key_digest
            or set(self.change_summary.changed_fields) - {"state", "version"}
            or any(
                s is not None
                and s
                not in {"draft", "submitted", "cancelled"}
                | (
                    {"awaiting_review", "needs_supplement"}
                    if self.action == "inspection.cancel" and s == self.change_summary.from_state
                    else set()
                )
                for s in (self.change_summary.from_state, self.change_summary.to_state)
            )
            or (
                self.action != "observation.submit"
                and (self.evidence_snapshot_refs or self.change_summary.evidence_count)
            )
        ):
            raise ValueError("inspection_audit_domain_invalid")
        return self
