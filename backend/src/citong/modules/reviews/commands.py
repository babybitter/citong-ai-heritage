import hashlib
import re
from dataclasses import dataclass, field
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from citong.api.contracts import UtcTimestamp, VersionString
from citong.modules.assets.commands import Command, Note, canonical
from citong.modules.conditions.commands import Correct, Link, Merge, Split, Unlink
from citong.modules.identity.authentication import AuthError


class LinkInstruction(Command):
    kind: Literal["link"]
    body: Link


class UnlinkInstruction(Command):
    kind: Literal["unlink"]
    target_id: UUID
    body: Unlink


class CorrectInstruction(Command):
    kind: Literal["correct"]
    target_id: UUID
    body: Correct


class MergeInstruction(Command):
    kind: Literal["merge"]
    body: Merge


class SplitInstruction(Command):
    kind: Literal["split"]
    target_id: UUID
    body: Split


Instruction = Annotated[
    LinkInstruction | UnlinkInstruction | CorrectInstruction | MergeInstruction | SplitInstruction,
    Field(discriminator="kind"),
]
Scope = Annotated[
    str, Field(strict=True, min_length=1, max_length=128, pattern=r"^[a-z][a-z0-9_.-]*$")
]


class Assignment(Command):
    expert_account_id: UUID
    professional_scope: Scope
    valid_until: UtcTimestamp
    reason: Note


class AssignInspection(Assignment):
    expected_execution_version: VersionString


class AssignCondition(Assignment):
    instruction: Instruction


class Reassign(Assignment):
    expected_version: VersionString
    expected_execution_version: VersionString | None = None
    instruction: Instruction | None = None


class SecondOpinion(Assignment):
    expected_version: VersionString


class Act(Command):
    expected_version: VersionString
    reason: Note


class Accept(Act):
    pass


class HumanRisk(Command):
    observation_id: UUID
    observation_version: VersionString
    candidate_id: UUID | None = None
    assessment: Literal["undetermined", "needs_retest", "confirmed_issue", "false_positive"]
    risk_opinion: Note
    basis: Note
    change_description: Note | None = None


class CoverageStatement(Command):
    point_id: UUID
    coverage: Literal["covered", "limited"]
    basis: Note


class Decide(Act):
    outcome: Literal["confirmed", "corrected", "false_positive"]
    opinion: Note
    risk_opinions: Annotated[list[HumanRisk], Field(max_length=20)] = Field(default_factory=list)
    coverage_statements: Annotated[list[CoverageStatement], Field(max_length=20)] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def precise_risk_records(self):
        if len({s.point_id for s in self.coverage_statements}) != len(self.coverage_statements):
            raise ValueError("duplicate_coverage_point")
        if len(
            {(row.observation_id, row.observation_version) for row in self.risk_opinions}
        ) != len(self.risk_opinions) or any(
            (row.assessment == "false_positive") != (self.outcome == "false_positive")
            for row in self.risk_opinions
        ):
            raise ValueError("risk_opinion_scope_or_disposition_conflict")
        return self


class MissingItem(Command):
    point_id: UUID
    requirement: Annotated[str, Field(strict=True, min_length=1, max_length=400)]

    @model_validator(mode="after")
    def useful_requirement(self):
        if not self.requirement.strip():
            raise ValueError("missing_requirement_required")
        return self


class RequestEvidence(Act):
    opinion: Note
    missing_items: Annotated[list[MissingItem], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def unique_missing(self):
        if len({v.point_id for v in self.missing_items}) != len(self.missing_items):
            raise ValueError("duplicate_missing_point")
        return self


class Dispute(Act):
    pass


KINDS = {
    AssignInspection: "assign_inspection",
    AssignCondition: "assign_condition",
    Reassign: "reassign",
    Accept: "accept",
    Decide: "decide",
    RequestEvidence: "request_evidence",
    Dispute: "dispute",
    SecondOpinion: "second_opinion",
}
ACTIONS = {
    "assign_inspection": "review.assign",
    "assign_condition": "review.assign",
    "reassign": "review.assign",
    "accept": "review.accept",
    "decide": "review.decide",
    "request_evidence": "review.evidence.request",
    "dispute": "review.dispute",
    "second_opinion": "review.assign",
}


@dataclass(frozen=True)
class Operation:
    command: object
    kind: str
    target_id: UUID | None
    key: str = field(repr=False)
    fingerprint: str

    @classmethod
    def build(cls, command, key, target=None):
        kind = KINDS.get(type(command))
        if (
            not kind
            or not isinstance(key, str)
            or not re.fullmatch(r"[!-~]{8,128}", key)
            or (kind != "assign_condition") != isinstance(target, UUID)
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        body = command.model_dump(mode="json")
        if isinstance(command, Decide) and not command.risk_opinions:
            body.pop("risk_opinions")
        if isinstance(command, Decide) and not command.coverage_statements:
            body.pop("coverage_statements")
        payload = {
            "contract": "T055-v1",
            "kind": kind,
            "target": str(target) if target else None,
            "body": body,
        }
        return cls(command, kind, target, key, hashlib.sha256(canonical(payload)).hexdigest())
