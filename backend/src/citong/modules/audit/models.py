"""Trusted server-side event input. Never bind this model to a write HTTP endpoint."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from citong.api.contracts import VersionString

SHA256 = Annotated[str, Field(strict=True, pattern=r"^[a-f0-9]{64}(?![\s\S])")]
EventType = Literal[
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
    action: Literal["capture.execute", "unregistered"]
    object_kind: Literal["upload"] | None = None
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
    fingerprint_version: Literal["T037-v1", "T040-v1"] | None = None

    @model_validator(mode="after")
    def valid_responsibility(self):
        outcomes = {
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
                or self.object_kind != "upload"
                or self.action != "capture.execute"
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
        return self
