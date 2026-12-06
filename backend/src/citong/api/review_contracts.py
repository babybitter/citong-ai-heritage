from typing import Literal
from uuid import UUID

from pydantic import Field

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.api.observation_contracts import ObservationResponse
from citong.modules.reviews.commands import Instruction, MissingItem

ReviewState = Literal[
    "assigned",
    "in_review",
    "confirmed",
    "corrected",
    "false_positive",
    "needs_evidence",
    "disputed",
]


class ReviewResult(ResponseModel):
    project_id: UUID
    review_id: UUID
    version: VersionString
    state: ReviewState
    decision_id: UUID | None
    execution_id: UUID | None
    execution_version: VersionString | None
    relationship_applied: Literal[False]


class ReviewCommandResponse(ResponseModel):
    operation_id: UUID
    state: Literal["succeeded"]
    result: ReviewResult


class ReviewSummary(ResponseModel):
    project_id: UUID
    review_id: UUID
    version: VersionString
    state: ReviewState
    kind: Literal["inspection", "condition"]
    execution_id: UUID | None
    component_id: UUID | None
    expert_account_id: UUID
    expert_actor_id: UUID
    professional_scope: str
    evidence_fingerprint: str
    decision_id: UUID | None
    created_at: UtcTimestamp


class ReviewSourceReference(ResponseModel):
    observation_id: UUID
    observation_version: VersionString
    execution_id: UUID
    snapshot_id: UUID
    manifest_sha256: str
    point_id: UUID
    point_version: VersionString


class WorkingImage(ResponseModel):
    file_id: UUID
    original_file_id: UUID
    capture_id: UUID
    coordinate_space_id: UUID
    sha256: str
    width: int
    height: int


class ReviewRegion(ResponseModel):
    working_image_id: UUID
    coordinate_space_id: UUID
    x1: float
    y1: float
    x2: float
    y2: float


class ReviewCandidate(ResponseModel):
    candidate_id: UUID
    candidate_key: str
    origin_kind: Literal["human", "model"]
    label_hint: str | None
    reason: str
    region: ReviewRegion | None


class ReviewEvidencePage(ResponseModel):
    review_id: UUID
    review_version: VersionString
    evidence_fingerprint: str
    observation: ObservationResponse
    working_images: list[WorkingImage]
    candidates: list[ReviewCandidate] = Field(max_length=100)
    next_cursor: str | None


class ModelFinding(ResponseModel):
    candidate_id: UUID
    candidate_key: str
    label: str | None
    confidence: float | None


class ModelRunSummary(ResponseModel):
    id: UUID
    run_key: str
    model_name: str
    model_version: str
    run_state: Literal["completed", "inconclusive", "failed"]
    input_quality: Literal["usable", "insufficient", "unknown"]
    result_file_id: UUID | None
    failure_reason: str | None
    created_at: UtcTimestamp
    candidates: list[ModelFinding]


class RiskOpinionSummary(ResponseModel):
    decision_id: UUID
    review_id: UUID
    review_version: VersionString
    expert_account_id: UUID
    expert_actor_id: UUID
    created_at: UtcTimestamp
    assessment: Literal["undetermined", "needs_retest", "confirmed_issue", "false_positive"]
    risk_opinion: str
    basis: str
    change_description: str | None
    candidate_id: UUID | None


class Interpretation(ResponseModel):
    model: str
    human: str
    confidence_meaning: str
    scope: str


class RiskConclusions(ResponseModel):
    review_id: UUID
    review_version: VersionString
    review_state: ReviewState
    observation_id: UUID
    observation_version: VersionString
    snapshot_id: UUID
    manifest_sha256: str
    model_runs: list[ModelRunSummary]
    expert_opinions: list[RiskOpinionSummary]
    interpretation: Interpretation


class ReviewResponse(ReviewSummary):
    submitted_version: VersionString | None
    inspection_version: VersionString | None
    predecessor_review_id: UUID | None
    predecessor_version: VersionString | None
    predecessor_decision_id: UUID | None
    operation_id: UUID
    changed_by_account_id: UUID
    changed_by_actor_id: UUID
    reason: str
    valid_from: UtcTimestamp
    valid_until: UtcTimestamp
    condition_command: Instruction | None
    sources: list[ReviewSourceReference] = Field(max_length=200)


class ReviewDecisionResponse(ResponseModel):
    id: UUID
    project_id: UUID
    review_id: UUID
    review_version: VersionString
    operation_id: UUID
    outcome: Literal["confirmed", "corrected", "false_positive", "needs_evidence"]
    opinion: str
    reason: str
    missing_items: list[MissingItem] = Field(max_length=20)
    expert_account_id: UUID
    expert_actor_id: UUID
    professional_scope: str
    evidence_fingerprint: str
    created_at: UtcTimestamp


class ReviewPage(ResponseModel):
    items: list[ReviewSummary] = Field(max_length=100)
    next_cursor: str | None
    evaluated_at: UtcTimestamp


class ObservationReviewItem(ResponseModel):
    review: ReviewResponse
    decision: ReviewDecisionResponse
    current_review_version: VersionString
    current_review_state: ReviewState


class ObservationReviewPage(ResponseModel):
    items: list[ObservationReviewItem] = Field(max_length=100)
    next_cursor: str | None
    evaluated_at: UtcTimestamp
