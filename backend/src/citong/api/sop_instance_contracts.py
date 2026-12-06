from typing import Any, Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, StrictStr

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.sop.runtime import (
    AdvanceInstanceCommand,
    CreateInstanceCommand,
    EscalateInstanceCommand,
    EvidenceRefInput,
    InstanceActionCommand,
)
from citong.modules.sop.runtime_human import (
    HumanEscalateCommand,
    HumanPauseCommand,
    HumanReassignCommand,
    HumanSignCommand,
    HumanSupplementCommand,
)


class SopInstanceStepResponse(ResponseModel):
    id: UUID
    step_generation: StrictInt
    step_id: StrictStr
    step_kind: Literal["work", "check", "expert_review", "end"]
    step_owner: Literal["inspector", "system", "expert", "manager"]
    status: Literal[
        "pending",
        "running",
        "waiting_human",
        "paused",
        "completed",
        "failed",
        "cancelled",
        "escalated",
    ]
    check_job_id: UUID | None = None
    required_evidence: list[StrictStr]
    evidence_refs: list[dict[str, Any]]
    assignee_account_id: UUID | None = None
    human_token: VersionString
    decision_outcome: StrictStr | None = None
    decision_reason: StrictStr | None = None
    entered_at: UtcTimestamp
    completed_at: UtcTimestamp | None = None


class SopInstanceResponse(ResponseModel):
    id: UUID
    project_id: UUID
    operation_id: UUID
    template_id: UUID
    template_revision: VersionString
    template_content_digest: StrictStr
    frozen_rule_versions: dict[str, Any]
    subject_kind: Literal["inspection", "observation", "followup", "condition"]
    subject_id: UUID
    subject_version: VersionString
    status: Literal[
        "running", "waiting_human", "paused", "failed", "completed", "cancelled", "escalated"
    ]
    current_step_id: StrictStr
    step_generation: StrictInt
    version: VersionString
    terminal_outcome: Literal["finished", "returned", "blocked", "escalated"] | None = None
    resume_step_id: StrictStr | None = None
    active_job_id: UUID | None = None
    last_error_code: StrictStr | None = None
    failure_reason: StrictStr | None = None
    escalation_reason: StrictStr | None = None
    cancel_reason: StrictStr | None = None
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    steps: list[SopInstanceStepResponse]
    allowed_actions: list[
        Literal[
            "advance",
            "resume",
            "retry",
            "escalate",
            "cancel",
            "human_sign",
            "human_reassign",
            "human_pause",
            "human_supplement",
            "human_escalate",
        ]
    ]


class SopInstancePageResponse(ResponseModel):
    items: list[SopInstanceResponse] = Field(max_length=100)
    next_cursor: str | None = Field(default=None, max_length=256)
    evaluated_at: UtcTimestamp
    can_create: StrictBool


class SopInstanceEventResponse(ResponseModel):
    id: UUID
    seq: StrictInt
    instance_id: UUID
    step_generation: StrictInt
    from_status: StrictStr | None = None
    to_status: StrictStr
    event_type: StrictStr
    step_id: StrictStr
    actor_account_id: UUID | None = None
    job_id: UUID | None = None
    dedupe_key: StrictStr | None = None
    request_id: UUID
    detail: dict[str, Any]
    occurred_at: UtcTimestamp


class SopInstanceEventPageResponse(ResponseModel):
    instance_id: UUID
    items: list[SopInstanceEventResponse]
    evaluated_at: UtcTimestamp


class RuleReplayItem(ResponseModel):
    event_id: UUID
    generation: StrictInt
    from_step_id: StrictStr
    recorded_target: StrictStr
    replayed_target: StrictStr | None
    verdict: Literal["matched", "different", "historical", "unsupported"]
    rule_version: StrictStr | None
    facts: dict[str, str]
    input_facts: dict[str, str]
    evidence_refs: list[dict[str, Any]]
    edge_index: StrictInt | None
    predicate: dict[str, str] | None


class SopReplayResponse(ResponseModel):
    project_id: UUID
    instance_id: UUID
    instance_version: VersionString
    template_revision: VersionString
    template_content_digest: StrictStr
    definition: dict[str, Any]
    available_actions: list[StrictStr]
    items: list[RuleReplayItem]


class SopHumanDecisionResponse(ResponseModel):
    id: UUID
    project_id: UUID
    instance_id: UUID
    step_generation: StrictInt
    step_id: StrictStr
    human_token: VersionString
    action: Literal[
        "human_sign", "human_reassign", "human_supplement", "human_escalate", "human_pause"
    ]
    decision_outcome: (
        Literal[
            "confirmed",
            "supplement",
            "escalate",
            "overdue_escalated",
            "paused",
            "reassigned",
            "supplemented",
        ]
        | None
    ) = None
    opinion: StrictStr
    reason: StrictStr
    evidence_refs: list[dict[str, Any]]
    assignee_account_id: UUID | None = None
    actor_account_id: UUID
    actor_subject_id: UUID
    authoritative_event_id: UUID
    occurred_at: UtcTimestamp


class SopHumanDecisionPageResponse(ResponseModel):
    instance_id: UUID
    items: list[SopHumanDecisionResponse]
    evaluated_at: UtcTimestamp


class SopHumanTodoItemResponse(ResponseModel):
    instance_id: UUID
    project_id: UUID
    template_id: UUID
    template_revision: VersionString
    subject_kind: Literal["inspection", "observation", "followup", "condition"]
    subject_id: UUID
    status: Literal["waiting_human", "paused"]
    current_step_id: StrictStr
    step_generation: StrictInt
    version: VersionString
    human_token: VersionString
    assignee_account_id: UUID | None = None
    deadline_at: UtcTimestamp | None = None
    overdue: StrictBool
    required_evidence: list[StrictStr]
    present_evidence_kinds: list[StrictStr]
    decision_count: StrictInt
    updated_at: UtcTimestamp


class SopHumanTodoPageResponse(ResponseModel):
    items: list[SopHumanTodoItemResponse]
    evaluated_at: UtcTimestamp


__all__ = [
    "AdvanceInstanceCommand",
    "CreateInstanceCommand",
    "EscalateInstanceCommand",
    "EvidenceRefInput",
    "HumanEscalateCommand",
    "HumanPauseCommand",
    "HumanReassignCommand",
    "HumanSignCommand",
    "HumanSupplementCommand",
    "InstanceActionCommand",
    "SopHumanDecisionPageResponse",
    "SopHumanDecisionResponse",
    "SopHumanTodoItemResponse",
    "SopHumanTodoPageResponse",
    "SopInstanceEventPageResponse",
    "SopInstanceEventResponse",
    "SopInstancePageResponse",
    "SopInstanceResponse",
    "SopInstanceStepResponse",
]
