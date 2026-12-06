import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, Field, field_validator, model_validator

from citong.api.contracts import VersionString
from citong.modules.assets.commands import Command, Name, Note, canonical
from citong.modules.identity.authentication import AuthError


class Point(Command):
    asset_id: UUID
    asset_version: VersionString


class PlanFields(Command):
    name: Name
    scope_description: Note
    assignee_account_id: UUID
    due_at: AwareDatetime
    points: Annotated[list[Point], Field(min_length=1, max_length=20)]
    reason: Note

    @field_validator("due_at", mode="before")
    @classmethod
    def exact_timestamp(cls, value):
        if not isinstance(value, (str, datetime)):
            raise ValueError("timestamp_string_required")
        return value

    @model_validator(mode="after")
    def unique_points(self):
        if len({p.asset_id for p in self.points}) != len(self.points):
            raise ValueError("duplicate_point")
        return self


class CreatePlan(PlanFields):
    code: Annotated[str, Field(strict=True, pattern=r"^[A-Z0-9][A-Z0-9_-]{1,63}$")]

    @field_validator("code")
    @classmethod
    def exact_code(cls, value):
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,63}", value):
            raise ValueError("canonical_code_required")
        return value


class RevisePlan(PlanFields):
    expected_version: VersionString


class Transition(Command):
    expected_version: VersionString
    reason: Note


class StartInspection(Transition):
    pass


class AssignInspection(Transition):
    assignee_account_id: UUID


class CancelInspection(Transition):
    pass


class SubmissionItem(Command):
    point_id: UUID
    observation_id: UUID
    observation_version: VersionString
    snapshot_id: UUID
    manifest_sha256: Annotated[str, Field(strict=True, pattern=r"^[a-f0-9]{64}$")]


class SubmitInspection(Transition):
    items: Annotated[list[SubmissionItem], Field(min_length=1, max_length=20)]

    @model_validator(mode="after")
    def unique_points(self):
        if len({i.point_id for i in self.items}) != len(self.items):
            raise ValueError("duplicate_submission_point")
        return self


KINDS = {
    CreatePlan: "create",
    RevisePlan: "revise",
    StartInspection: "start",
    AssignInspection: "assign",
    CancelInspection: "cancel",
    SubmitInspection: "submit",
}
ACTIONS = {
    "create": "inspection.plan.maintain",
    "revise": "inspection.plan.maintain",
    "start": "inspection.start",
    "assign": "inspection.assign",
    "cancel": "inspection.cancel",
    "submit": "observation.submit",
}


@dataclass(frozen=True)
class InspectionOperation:
    command: object
    target_id: UUID | None
    kind: str
    key: str = field(repr=False)
    fingerprint: str

    @classmethod
    def build(cls, command, key, target_id=None):
        kind = KINDS.get(type(command))
        if (
            not kind
            or not isinstance(key, str)
            or not re.fullmatch(r"[!-~]{8,128}", key)
            or ((kind != "create") != isinstance(target_id, UUID))
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        payload = {
            "version": "T047-v1",
            "kind": kind,
            "target": str(target_id) if target_id else None,
            "body": command.model_dump(mode="json"),
        }
        return cls(command, target_id, kind, key, hashlib.sha256(canonical(payload)).hexdigest())
