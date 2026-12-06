from typing import Literal
from uuid import UUID

from pydantic import Field

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.conditions.commands import MAX_READABLE_ACTIVE_LINKS

Tracking = Literal["draft", "tracking", "inactive", "archived", "superseded"]


class CandidateResult(ResponseModel):
    project_id: UUID
    component_id: UUID
    candidate_id: UUID
    observation_id: UUID
    observation_version: VersionString


class CandidateSource(CandidateResult):
    execution_id: UUID | None
    point_id: UUID
    point_version: VersionString
    origin_kind: Literal["human", "model"]
    created_at: UtcTimestamp


class CreateConditionResult(ResponseModel):
    project_id: UUID
    component_id: UUID
    condition_id: UUID
    version: VersionString
    event_id: UUID


class ConditionVersionRef(ResponseModel):
    condition_id: UUID
    version: VersionString


class LinkVersionRef(ResponseModel):
    link_id: UUID
    version: VersionString


class ParticipantRef(ResponseModel):
    condition_id: UUID
    role: Literal["source", "target"]
    before_version: VersionString | None
    after_version: VersionString


class RelationshipResult(ResponseModel):
    project_id: UUID
    component_id: UUID
    event_id: UUID
    condition_versions: list[ConditionVersionRef] = Field(max_length=40)
    link_versions: list[LinkVersionRef] = Field(max_length=2100)
    participants: list[ParticipantRef] = Field(max_length=40)
    authority_receipt_id: UUID


class ConditionCommandResponse(ResponseModel):
    operation_id: UUID
    state: Literal["succeeded"]
    result: CandidateResult | CreateConditionResult | RelationshipResult


class ConditionResponse(ResponseModel):
    project_id: UUID
    condition_id: UUID
    code: str
    version: VersionString
    component_id: UUID
    component_version: VersionString
    title: str
    tracking_state: Tracking
    professional_state: None
    event_id: UUID
    created_at: UtcTimestamp


class ConditionSummary(ResponseModel):
    id: UUID
    code: str
    version: VersionString
    title: str
    tracking_state: Tracking


class ConditionPage(ResponseModel):
    items: list[ConditionSummary] = Field(max_length=100)
    component_id: UUID
    next_cursor: str | None
    evaluated_at: UtcTimestamp


class LinkRevision(ResponseModel):
    project_id: UUID
    link_id: UUID
    version: VersionString
    condition_id: UUID
    condition_version: VersionString
    relation_state: Literal["active", "unlinked"]
    scope_basis: str
    event_id: UUID
    created_at: UtcTimestamp


class LinkResponse(LinkRevision):
    candidate_id: UUID


class ActiveLinks(ResponseModel):
    condition_id: UUID
    condition_version: VersionString
    items: list[LinkResponse] = Field(max_length=MAX_READABLE_ACTIVE_LINKS)
    evaluated_at: UtcTimestamp


class ConditionRevision(ResponseModel):
    project_id: UUID
    condition_id: UUID
    version: VersionString
    title: str
    tracking_state: Tracking
    event_id: UUID
    created_at: UtcTimestamp


class LineageParticipant(ResponseModel):
    project_id: UUID
    event_id: UUID
    condition_id: UUID
    participant_role: Literal["source", "target"]
    before_version: VersionString | None
    after_version: VersionString


class ConditionEvent(ResponseModel):
    id: UUID
    project_id: UUID
    event_kind: Literal[
        "create_condition", "revise_condition", "link", "unlink", "correct", "merge", "split"
    ]
    reason: str
    created_at: UtcTimestamp
    author_account_id: UUID
    author_membership_id: UUID
    author_authorization_version: VersionString
    author_authorization_status: Literal["active"]


class AuthorityReceipt(ResponseModel):
    id: UUID
    decision_id: UUID
    decision_version: VersionString
    expert_account_id: UUID
    expert_actor_id: UUID
    review_assignment_id: UUID
    professional_scope: str
    source_reference: str
    authority_reason: str
    proposal_fingerprint: str
    consumed_at: UtcTimestamp


class ConditionEventResponse(ResponseModel):
    project_id: UUID
    component_id: UUID
    event: ConditionEvent
    condition_changes: list[ConditionRevision] = Field(max_length=40)
    association_changes: list[LinkRevision] = Field(max_length=2100)
    participants: list[LineageParticipant] = Field(max_length=40)
    authority: AuthorityReceipt | None


class ConditionEventPage(ResponseModel):
    condition_id: UUID
    items: list[ConditionEvent] = Field(max_length=100)
    next_cursor: str | None
    evaluated_at: UtcTimestamp
