from typing import Literal
from uuid import UUID

from pydantic import Field

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString


class PointResponse(ResponseModel):
    asset_id: UUID
    asset_version: VersionString


class InspectionRevisionResponse(ResponseModel):
    id: UUID
    project_id: UUID
    version: VersionString
    responsible_account_id: UUID
    responsible_actor_id: UUID
    assignee_account_id: UUID
    assignee_actor_id: UUID
    assignee_membership_id: UUID
    due_at: UtcTimestamp
    changed_by_account_id: UUID
    changed_by_membership_id: UUID
    changed_by_authorization_version: VersionString
    reason: str
    changed_at: UtcTimestamp
    created_at: UtcTimestamp
    points: list[PointResponse] = Field(min_length=1, max_length=20)


class PlanResponse(InspectionRevisionResponse):
    plan_id: UUID
    code: str
    name: str
    scope_description: str


class ExecutionResponse(InspectionRevisionResponse):
    execution_id: UUID
    plan_id: UUID
    plan_version: VersionString
    state: Literal["draft", "submitted", "awaiting_review", "needs_supplement", "cancelled"]


class PlanPageResponse(ResponseModel):
    items: list[PlanResponse] = Field(max_length=100)
    next_cursor: str | None
    evaluated_at: UtcTimestamp


class ExecutionPageResponse(ResponseModel):
    items: list[ExecutionResponse] = Field(max_length=100)
    next_cursor: str | None
    evaluated_at: UtcTimestamp


class PlanCommandResponse(ResponseModel):
    operation_id: UUID
    state: Literal["succeeded"]
    outcome: Literal["created", "updated"]
    result: PlanResponse


class ExecutionCommandResponse(ResponseModel):
    operation_id: UUID
    state: Literal["succeeded"]
    outcome: Literal["created", "updated", "already_started"]
    result: ExecutionResponse
