import hashlib
import re
from dataclasses import dataclass, field
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from citong.api.contracts import UtcTimestamp, VersionString
from citong.modules.assets.commands import Command, Note, canonical
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.commands import SubmissionItem


class EvidenceItem(Command):
    file_id: UUID
    capture_id: UUID
    role: Literal["overall", "context", "detail"]


class ObservationFields(Command):
    description: Annotated[str, Field(strict=True, min_length=1, max_length=4000)]
    limitations: Annotated[str, Field(strict=True, min_length=1, max_length=2000)]
    observed_at: UtcTimestamp | None = None
    time_certainty: Literal["unknown", "known", "estimated"] = "unknown"
    reason: Note

    @model_validator(mode="after")
    def time_pair(self):
        if (self.observed_at is None) != (self.time_certainty == "unknown"):
            raise ValueError("observation_time_pair_invalid")
        if not self.description.strip() or not self.limitations.strip():
            raise ValueError("nonempty_description_required")
        return self


class CreateObservation(ObservationFields):
    expected_execution_version: VersionString
    point_id: UUID
    point_version: VersionString
    code: Annotated[str, Field(strict=True, pattern=r"^[A-Z0-9][A-Z0-9_-]{1,63}$")]

    @model_validator(mode="after")
    def canonical_code(self):
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,63}", self.code):
            raise ValueError("invalid_observation_code")
        return self


class ReviseObservation(ObservationFields):
    expected_execution_version: VersionString
    expected_version: VersionString


class BindEvidence(Command):
    expected_execution_version: VersionString
    expected_version: VersionString
    files: Annotated[list[EvidenceItem], Field(min_length=1, max_length=20)]
    reason: Note

    @model_validator(mode="after")
    def unique_files(self):
        if len({f.file_id for f in self.files}) != len(self.files):
            raise ValueError("duplicate_evidence_file")
        return self


class RequestSupplement(Command):
    expected_execution_version: VersionString
    reason: Note


class SubmitSupplement(Command):
    expected_execution_version: VersionString
    items: Annotated[list[SubmissionItem], Field(min_length=1, max_length=20)]
    reason: Note

    @model_validator(mode="after")
    def unique_points(self):
        if len({item.point_id for item in self.items}) != len(self.items):
            raise ValueError("duplicate_submission_point")
        return self


KINDS = {
    CreateObservation: "create",
    ReviseObservation: "revise",
    BindEvidence: "bind",
    RequestSupplement: "request_supplement",
    SubmitSupplement: "submit_supplement",
}
ACTIONS = {
    "create": "capture.execute",
    "revise": "capture.execute",
    "bind": "capture.execute",
    "request_supplement": "observation.submit",
    "submit_supplement": "observation.supplement",
}


@dataclass(frozen=True)
class ObservationOperation:
    command: object
    execution_id: UUID
    target_id: UUID | None
    kind: str
    key: str = field(repr=False)
    fingerprint: str

    @classmethod
    def build(cls, command, execution, key, target=None):
        kind = KINDS.get(type(command))
        if (
            not kind
            or not isinstance(execution, UUID)
            or not isinstance(key, str)
            or not re.fullmatch(r"[!-~]{8,128}", key)
            or (kind in {"revise", "bind"} and not isinstance(target, UUID))
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        target = target if kind in {"create", "revise", "bind"} else execution
        body = {
            "version": "T051-v1",
            "kind": kind,
            "execution": str(execution),
            "target": str(target) if target else None,
            "body": command.model_dump(mode="json"),
        }
        return cls(
            command, execution, target, kind, key, hashlib.sha256(canonical(body)).hexdigest()
        )
