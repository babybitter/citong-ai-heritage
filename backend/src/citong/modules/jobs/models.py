from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

from citong.api.contracts import VersionString
from citong.modules.assets.commands import Command, Note, canonical

JOB_STATUSES = frozenset({"queued", "running", "succeeded", "failed", "cancelled"})
TERMINAL_JOB_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
DISALLOWED_JOB_ACTIONS = frozenset({"followup.close.professional", "followup.close.checked"})


class RetryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    max_attempts: int = Field(default=3, ge=1, le=20)
    initial_backoff_ms: int = Field(default=200, ge=0, le=60000)
    backoff_multiplier: float = Field(default=2.0, ge=1.0, le=10.0)
    max_backoff_ms: int = Field(default=30000, ge=0, le=300000)
    lease_seconds: int = Field(default=30, ge=1, le=3600)

    def delay_ms_for_attempt(self, failed_attempt_no: int) -> int:
        if failed_attempt_no <= 0:
            return self.initial_backoff_ms
        raw = int(self.initial_backoff_ms * (self.backoff_multiplier ** (failed_attempt_no - 1)))
        return min(self.max_backoff_ms, max(0, raw))


class SubmitJobCommand(Command):
    job_kind: StrictStr = Field(min_length=2, max_length=64, pattern=r"^[a-z][a-z0-9_.-]{1,63}$")
    target_kind: StrictStr = Field(
        default="job_collection", min_length=1, max_length=32, pattern=r"^[a-z][a-z0-9_]{0,31}$"
    )
    target_id: UUID | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    max_attempts: StrictInt | None = Field(default=None, ge=1, le=20)
    lease_seconds: StrictInt | None = Field(default=None, ge=1, le=3600)
    reason: Note

    @field_validator("payload")
    @classmethod
    def check_payload_size(cls, value: dict[str, Any]) -> dict[str, Any]:
        encoded = canonical(value)
        if len(encoded) > 32768:
            raise ValueError("job_payload_too_large")
        return value


class CancelJobCommand(Command):
    expected_version: VersionString
    reason: Note


class RetryJobCommand(Command):
    expected_version: VersionString
    reason: Note
    additional_attempts: StrictInt = Field(default=1, ge=1, le=10)


class RetryableJobError(RuntimeError):
    def __init__(self, code: str = "JOB_TRANSIENT_FAILURE", summary: str = "retryable_error"):
        super().__init__(summary)
        self.code = code
        self.summary = summary


class TerminalJobError(RuntimeError):
    def __init__(self, code: str = "JOB_TERMINAL_FAILURE", summary: str = "terminal_error"):
        super().__init__(summary)
        self.code = code
        self.summary = summary


class JobFencingError(RuntimeError):
    def __init__(self, code: str = "JOB_FENCING_CONFLICT"):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class JobExecutionResult:
    result_payload: dict[str, Any]
    result_key: str | None = None
    result_summary: dict[str, Any] | None = None
    on_commit: Callable[[Any, dict[str, Any]], None] | None = None


@dataclass(frozen=True)
class JobKindSpec:
    kind: str
    required_action: str
    handler: Callable[[dict[str, Any]], JobExecutionResult]
    default_retry: RetryPolicy = field(default_factory=RetryPolicy)
    allowed_target_kinds: frozenset[str] = frozenset({"job_collection"})
    require_service_token: bool = False
    on_terminal_failure: Callable[[Any, dict[str, Any], str], None] | None = None
    pin_payload: Callable[[Any, UUID, UUID, UUID, dict[str, Any]], dict[str, Any]] | None = None
    server_retry_policy: bool = False


@dataclass(frozen=True)
class ClaimedJob:
    job_id: UUID
    project_id: UUID
    operation_id: UUID
    job_kind: str
    required_action: str
    target_kind: str
    target_id: UUID
    authority_refs: tuple[dict[str, str], ...]
    expected_versions: dict[str, int]
    initiator_account_id: UUID
    input_snapshot: dict[str, Any]
    version: int
    fencing_token: int
    cancel_generation: int
    attempt_count: int
    max_attempts: int
    attempt_id: UUID
    run_id: UUID
    lease_id: UUID
    lease_until: datetime
    request_id: UUID
    correlation_id: UUID


JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]
