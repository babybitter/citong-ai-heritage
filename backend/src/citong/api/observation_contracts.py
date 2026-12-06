from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString


class SupplementRequirement(ResponseModel):
    point_id: UUID | None
    point_version: VersionString | None
    requirement: str = Field(min_length=1, max_length=500)


class SupplementRequirementsResponse(ResponseModel):
    project_id: UUID
    execution_id: UUID
    execution_version: VersionString
    items: list[SupplementRequirement] = Field(min_length=1, max_length=20)


class ObservationEvidence(ResponseModel):
    file_id: UUID
    capture_id: UUID
    role: Literal["overall", "context", "detail"]
    sha256: str
    source_kind: Literal["user_provided", "generated_fixture", "field_record"]
    captured_at: UtcTimestamp | None
    capture_time_source: Literal["unknown", "exif", "manual"]
    time_certainty: Literal["unknown", "known", "estimated"]


class ObservationResponse(ResponseModel):
    observation_id: UUID
    code: str
    project_id: UUID
    execution_id: UUID
    execution_version: VersionString
    execution_state: Literal[
        "draft", "submitted", "awaiting_review", "needs_supplement", "cancelled"
    ]
    version: VersionString
    point_id: UUID
    point_version: VersionString
    description: str
    limitations: str
    observed_at: UtcTimestamp | None
    time_certainty: Literal["unknown", "known", "estimated"]
    source_kind: Literal["user_provided", "design_fixture", "field_record"]
    reason: str
    author_account_id: UUID
    author_membership_id: UUID
    author_authorization_version: VersionString
    created_at: UtcTimestamp
    snapshot_id: UUID | None
    manifest_sha256: str | None
    evidence_state: Literal["unbound", "bound"]
    files: list[ObservationEvidence] = Field(max_length=20)
    missing_roles: list[Literal["overall", "context", "detail"]]


class ObservationPage(ResponseModel):
    items: list[ObservationResponse] = Field(max_length=100)
    next_cursor: str | None = None


class SupplementResponse(ResponseModel):
    project_id: UUID
    execution_id: UUID
    execution_version: VersionString
    state: Literal["needs_supplement", "submitted"]
    submitted_version: VersionString | None = None


class ObservationCommandResponse(ResponseModel):
    operation_id: UUID
    state: Literal["succeeded"]
    outcome: Literal["created", "updated"]
    result: ObservationResponse | SupplementResponse


class ObservationChange(ResponseModel):
    field: Literal[
        "description",
        "limitations",
        "observed_at",
        "time_certainty",
        "snapshot_id",
        "manifest_sha256",
        "files",
    ]
    before: Any
    after: Any


class ObservationDifference(ResponseModel):
    observation_id: UUID
    from_version: VersionString
    to_version: VersionString
    changes: list[ObservationChange] = Field(max_length=7)
