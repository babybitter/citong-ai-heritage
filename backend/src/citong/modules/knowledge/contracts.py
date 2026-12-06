from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.assets.commands import Command, Name, Note, Reference
from citong.modules.reviews.commands import Scope

State = Literal[
    "quarantined", "draft", "in_review", "reviewed", "effective", "withdrawn", "superseded"
]


class KnowledgeImport(Command):
    code: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")]
    edition: Name
    title: Name
    source_reference: Reference
    rights_reference: Reference
    professional_scope: Scope
    materials: list[Name] = Field(min_length=1, max_length=30)
    applicability: Note
    original_text: Annotated[str, Field(strict=True, min_length=1, max_length=262144)]
    valid_from: UtcTimestamp
    valid_until: UtcTimestamp | None = None
    origin: Literal["source", "legacy_quarantine"]
    expected_revision: VersionString | None = None
    reason: Note

    @model_validator(mode="after")
    def valid_source(self):
        if (
            not self.original_text.strip()
            or len(self.original_text.encode("utf-8")) > 524288
            or "\0" in self.original_text
        ):
            raise ValueError("invalid_source_content")
        if len(self.materials) != len(set(self.materials)) or (
            self.valid_until and self.valid_until <= self.valid_from
        ):
            raise ValueError("invalid_source_scope")
        if self.code.lower().startswith("legacy.") != (self.origin == "legacy_quarantine"):
            raise ValueError("legacy_source_namespace")
        return self


class KnowledgeChange(Command):
    expected_revision: VersionString
    version: VersionString
    basis: Note


class KnowledgeSummary(ResponseModel):
    project_id: UUID
    document_id: UUID
    code: str
    version: VersionString
    revision: VersionString
    title: str
    edition: str
    source_reference: str
    rights_reference: str
    professional_scope: str
    materials: list[str]
    applicability: str
    valid_from: UtcTimestamp
    valid_until: UtcTimestamp | None
    source_sha256: str
    state: State
    quarantined_source: bool
    basis: str
    allowed_actions: list[Literal["revise", "submit", "review", "publish", "withdraw"]]


class KnowledgeFragment(ResponseModel):
    document_id: UUID
    version: VersionString
    ordinal: int
    start_offset: int
    end_offset: int
    page_from: int
    page_to: int
    paragraph: int
    text: str


class KnowledgeEdition(KnowledgeSummary):
    original_text: str
    fragments: list[KnowledgeFragment]
    versions: list[VersionString]


class KnowledgeAdminPage(ResponseModel):
    items: list[KnowledgeSummary]
    next_cursor: str | None
    can_import: bool


class KnowledgeCitation(ResponseModel):
    document: KnowledgeSummary
    fragment: KnowledgeFragment


class KnowledgeHit(KnowledgeCitation):
    score: float


class KnowledgeSearch(ResponseModel):
    index_version: str
    evaluated_at: UtcTimestamp
    items: list[KnowledgeHit]


class AssistanceRequest(Command):
    question: Name
    material: Name | None = None
    observation: Note | None = None


class RuleHint(ResponseModel):
    rule_id: str
    matched: str
    context: Literal["assertion", "reported", "negated"]
    message: str


class AssistanceResponse(ResponseModel):
    run_id: UUID
    generator: str
    prompt_version: str
    rule_version: str
    index_version: str
    disposition: Literal["source_candidates", "expert_review"]
    reported_observation: str | None
    possible_causes: list[str]
    evidence_requests: list[str]
    references: list[KnowledgeHit]
    hints: list[RuleHint]
    requires_expert: Literal[True]


class KnowledgeResult(ResponseModel):
    document_id: UUID
    version: VersionString
    revision: VersionString
    state: State


class KnowledgeCommandResponse(ResponseModel):
    state: Literal["succeeded"]
    operation_id: UUID
    result: KnowledgeResult
