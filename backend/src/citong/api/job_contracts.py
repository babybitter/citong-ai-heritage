from typing import Any, Literal
from uuid import UUID

from pydantic import Field, StrictInt, StrictStr

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.jobs.models import CancelJobCommand, RetryJobCommand, SubmitJobCommand


class JobResponse(ResponseModel):
    id: UUID
    project_id: UUID
    operation_id: UUID
    job_kind: StrictStr
    required_action: StrictStr
    target_kind: StrictStr
    target_id: UUID
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    version: VersionString
    fencing_token: VersionString
    cancel_generation: StrictStr
    attempt_count: StrictInt
    max_attempts: StrictInt
    available_at: UtcTimestamp
    request_id: UUID
    correlation_id: UUID
    last_run_id: UUID | None = None
    last_attempt_id: UUID | None = None
    last_error_code: StrictStr | None = None
    last_error_summary: StrictStr | None = None
    result_summary: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    result_digest: StrictStr | None = None
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    started_at: UtcTimestamp | None = None
    completed_at: UtcTimestamp | None = None
    failed_at: UtcTimestamp | None = None
    cancelled_at: UtcTimestamp | None = None
    cancel_reason: StrictStr | None = None
    allowed_actions: list[Literal["cancel", "retry"]]


class JobEventResponse(ResponseModel):
    id: UUID
    seq: StrictInt
    job_id: UUID
    event_type: Literal[
        "queued",
        "running",
        "retry_scheduled",
        "lease_expired",
        "stale_rejected",
        "succeeded",
        "failed",
        "cancelled",
        "manual_retry_queued",
    ]
    job_status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    job_version: VersionString
    fencing_token: VersionString
    attempt_no: StrictInt
    run_id: UUID | None = None
    attempt_id: UUID | None = None
    request_id: UUID
    correlation_id: UUID
    operation_id: UUID
    actor_account_id: UUID | None = None
    reason_code: StrictStr | None = None
    detail: dict[str, Any]
    occurred_at: UtcTimestamp


class JobAttemptResponse(ResponseModel):
    id: UUID
    attempt_no: StrictInt
    run_id: UUID
    fencing_token: VersionString
    worker_id: StrictStr
    status: Literal["running", "succeeded", "failed", "abandoned", "stale_rejected"]
    error_code: StrictStr | None = None
    request_id: UUID
    correlation_id: UUID
    operation_id: UUID
    started_at: UtcTimestamp
    finished_at: UtcTimestamp | None = None


class JobDetailResponse(JobResponse):
    events: list[JobEventResponse]
    attempts: list[JobAttemptResponse]


class JobPageResponse(ResponseModel):
    items: list[JobResponse] = Field(max_length=100)
    next_cursor: str | None = Field(default=None, max_length=256)
    evaluated_at: UtcTimestamp


class JobEventPageResponse(ResponseModel):
    job_id: UUID
    items: list[JobEventResponse]
    evaluated_at: UtcTimestamp


__all__ = [
    "CancelJobCommand",
    "JobAttemptResponse",
    "JobDetailResponse",
    "JobEventPageResponse",
    "JobEventResponse",
    "JobPageResponse",
    "JobResponse",
    "RetryJobCommand",
    "SubmitJobCommand",
]
