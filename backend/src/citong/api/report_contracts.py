from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from citong.api.annotation_contracts import Geometry
from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.api.periodic_report_contracts import PeriodicSnapshot
from citong.api.review_contracts import RiskConclusions
from citong.modules.assets.commands import Command, Name, Note, Reference
from citong.modules.evidence.measurement import RecordedMeasurement


class ManualCitation(Command):
    title: Name
    version: Name
    location: Note
    excerpt: Note
    limitations: Note


class FragmentReference(Command):
    document_id: UUID
    version: VersionString
    ordinal: Annotated[int, Field(strict=True, ge=1, le=2000)]


class FrozenFragmentCitation(FragmentReference):
    title: Name
    edition: Name
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_reference: Reference
    rights_reference: Reference
    page_from: int
    page_to: int
    paragraph: int
    start_offset: int
    end_offset: int
    location: Note
    excerpt: Note
    limitations: Note


class ReportText(Command):
    title: Name
    scope: Note
    audience: Name
    body: Annotated[str, Field(strict=True, max_length=50000)]
    limitations: Note
    citations: Annotated[list[ManualCitation | FragmentReference], Field(max_length=30)]


class FrozenReportText(ReportText):
    citations: Annotated[list[ManualCitation | FrozenFragmentCitation], Field(max_length=30)]


class GenerateReport(Command):
    review_id: UUID
    review_version: VersionString
    content: ReportText
    reason: Note


class ReportChange(Command):
    action: Literal["edit", "submit", "approve", "return", "publish", "revise"]
    expected_version: VersionString
    reason: Note
    content: ReportText | None = None
    review_version: VersionString | None = None
    review_id: UUID | None = None

    @model_validator(mode="after")
    def fields_for_action(self):
        changes_text = self.action in {"edit", "revise"}
        if (
            changes_text != (self.content is not None)
            or (self.review_version is not None and not changes_text)
            or (self.review_id is not None and self.review_version is None)
        ):
            raise ValueError("REPORT_CONTENT_NOT_VALID_FOR_ACTION")
        return self


class ReportSummary(ResponseModel):
    report_id: UUID
    code: str
    version: VersionString
    edition: VersionString
    state: Literal["draft", "in_review", "reviewed", "published"]
    title: str
    created_at: UtcTimestamp


class ReportPage(ResponseModel):
    items: list[ReportSummary] = Field(max_length=100)
    next_cursor: str | None


class ReportFile(ResponseModel):
    role: str
    file_id: UUID
    capture_id: UUID
    sha256: str
    width: int | None
    height: int | None
    orientation: int | None


class ReportAnnotation(ResponseModel):
    id: UUID
    annotation_id: UUID
    version: VersionString
    working_image_id: UUID
    coordinate_space_id: UUID
    geometry: Geometry
    label: str
    reason: str
    origin_kind: Literal["human", "model"]
    author_account_id: UUID
    created_at: UtcTimestamp


class ReportEvidence(ResponseModel):
    snapshot_id: UUID
    manifest_sha256: str
    files: list[ReportFile]
    annotations: list[ReportAnnotation]


class ReportObservation(ResponseModel):
    observation_id: UUID
    observation_version: VersionString
    point_id: UUID
    point_version: VersionString
    description: str
    limitations: str
    observed_at: UtcTimestamp | None
    evidence: ReportEvidence
    annotation_snapshots: list[ReportEvidence]
    risk: RiskConclusions
    measurements: list[RecordedMeasurement] = Field(
        default_factory=list, exclude_if=lambda rows: not rows
    )


class ReportDecision(ResponseModel):
    id: UUID
    review_version: VersionString
    outcome: str
    opinion: str
    reason: str
    expert_account_id: UUID
    expert_actor_id: UUID
    created_at: UtcTimestamp


class ReportSource(ResponseModel):
    review_id: UUID
    review_version: VersionString
    state: str
    professional_scope: str
    evidence_fingerprint: str
    contributors: list[UUID]
    decision: ReportDecision | None
    observations: list[ReportObservation]
    execution_id: UUID | None
    component_id: UUID | None


class ReportTemplate(ResponseModel):
    id: Literal["inspection-report"]
    version: Literal["1"]


class ReportSnapshot(ResponseModel):
    template: ReportTemplate
    content: FrozenReportText
    source: ReportSource
    report_id: UUID
    edition: VersionString
    predecessor_digest: str | None
    periodic: PeriodicSnapshot | None = None


class ReportDocument(ReportSummary):
    source_review_id: UUID
    source_review_version: VersionString
    content_digest: str = Field(pattern="^[a-f0-9]{64}$")
    predecessor_digest: str | None
    changed_by_account_id: UUID
    changed_by_actor_id: UUID
    reviewer_actor_id: UUID | None
    reason: str
    snapshot: ReportSnapshot
