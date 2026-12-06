from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.assets.commands import Command, Name, Note
from citong.modules.reviews.commands import Scope

FollowupState = Literal[
    "unclaimed",
    "in_progress",
    "feedback_submitted",
    "awaiting_acceptance",
    "professionally_checked",
    "closed",
    "cancelled",
]
Role = Literal["overall", "context", "detail"]


class FollowupSource(Command):
    execution_id: UUID
    observation_id: UUID
    observation_version: VersionString
    snapshot_id: UUID
    manifest_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class FollowupRequirement(Command):
    view: Name
    role: Role


class FollowupView(Command):
    view: Name
    file_id: UUID


class CreateFollowup(Command):
    condition_id: UUID
    condition_version: VersionString
    point_id: UUID
    point_version: VersionString
    baseline: FollowupSource | None = None
    assignee_account_id: UUID
    due_at: UtcTimestamp
    purpose: Literal["recapture", "remeasure"]
    requirements: list[FollowupRequirement] = Field(min_length=1, max_length=20)
    instructions: Note
    professional_scope: Scope
    reason: Note

    @model_validator(mode="after")
    def unique_views(self):
        if len({r.view for r in self.requirements}) != len(self.requirements):
            raise ValueError("duplicate_required_view")
        return self


class FollowupAction(Command):
    expected_version: VersionString
    reason: Note


class ReassignFollowup(FollowupAction):
    assignee_account_id: UUID
    due_at: UtcTimestamp


class FollowupFeedback(FollowupAction):
    source: FollowupSource
    views: list[FollowupView] = Field(max_length=20)
    observation: Note
    limitations: Note

    @model_validator(mode="after")
    def unique_files_and_views(self):
        if len({v.view for v in self.views}) != len(self.views) or len(
            {v.file_id for v in self.views}
        ) != len(self.views):
            raise ValueError("duplicate_file_or_view")
        return self


class RouteFollowup(FollowupAction):
    expert_account_id: UUID


class AcceptFollowup(FollowupAction):
    review_id: UUID
    review_version: VersionString
    decision_id: UUID


class ReopenFollowup(FollowupAction):
    due_at: UtcTimestamp
    assignee_account_id: UUID


class FollowupResponse(ResponseModel):
    project_id: UUID
    followup_id: UUID
    version: VersionString
    state: FollowupState
    condition_id: UUID
    condition_version: VersionString
    point_id: UUID
    point_version: VersionString
    baseline: FollowupSource | None
    predecessor_id: UUID | None
    purpose: Literal["recapture", "remeasure"]
    instructions: str
    professional_scope: str
    requirements: list[FollowupRequirement]
    assignee_account_id: UUID
    assignee_actor_id: UUID
    manager_account_id: UUID
    expert_account_id: UUID | None
    due_at: UtcTimestamp
    overdue: bool
    evaluated_at: UtcTimestamp
    feedback: FollowupFeedback | None
    missing_views: list[str]
    acceptance: AcceptFollowup | None
    changed_by_account_id: UUID
    changed_by_actor_id: UUID
    created_at: UtcTimestamp
    reason: str


class FollowupPage(ResponseModel):
    items: list[FollowupResponse] = Field(max_length=100)
    next_cursor: str | None
    evaluated_at: UtcTimestamp


class FollowupImage(ResponseModel):
    file_id: UUID
    capture_id: UUID
    sha256: str
    role: str
    captured_at: UtcTimestamp | None
    capture_time_source: str
    scale: Literal["present", "absent", "unknown"]
    source_kind: str


class FollowupAnnotationRef(ResponseModel):
    annotation_id: UUID
    version: VersionString
    coordinate_space_id: UUID


class FollowupComparison(ResponseModel):
    project_id: UUID
    followup_id: UUID
    followup_version: VersionString
    source: FollowupSource
    observed_at: UtcTimestamp | None
    description: str
    limitations: str
    files: list[FollowupImage] = Field(max_length=100)
    annotations: list[FollowupAnnotationRef]


class FollowupCommandResult(ResponseModel):
    followup_id: UUID
    version: VersionString
    state: FollowupState


class FollowupCommandResponse(ResponseModel):
    operation_id: UUID
    state: Literal["succeeded"]
    result: FollowupCommandResult
