import hashlib
import re
from dataclasses import dataclass, field
from typing import Annotated
from uuid import UUID

from pydantic import Field, model_validator

from citong.api.contracts import VersionString
from citong.modules.assets.commands import Command, Name, Note, canonical
from citong.modules.identity.authentication import AuthError

Code = Annotated[str, Field(strict=True, pattern=r"^[A-Z0-9][A-Z0-9_-]{1,63}$")]
MAX_ACTIVE_LINKS = 100
MAX_READABLE_ACTIVE_LINKS = MAX_ACTIVE_LINKS + 1


class Scoped(Command):
    component_id: UUID
    component_version: VersionString
    reason: Note


class Candidate(Scoped):
    expected_execution_version: VersionString
    observation_version: VersionString
    candidate_key: Code
    label_hint: Name | None = None


class Create(Scoped):
    code: Code
    title: Name


class ConditionVersion(Command):
    condition_id: UUID
    version: VersionString


class LinkVersion(Command):
    link_id: UUID
    version: VersionString


class Change(Scoped):
    conditions: Annotated[list[ConditionVersion], Field(min_length=1, max_length=20)]
    active_links: Annotated[list[LinkVersion], Field(max_length=MAX_ACTIVE_LINKS)]
    scope_basis: Note

    @model_validator(mode="after")
    def unique_refs(self):
        for values, key in ((self.conditions, "condition_id"), (self.active_links, "link_id")):
            if len({getattr(v, key) for v in values}) != len(values):
                raise ValueError("duplicate_reference")
        return self


class Link(Change):
    candidate_id: UUID
    condition_id: UUID


class Unlink(Change):
    expected_link_version: VersionString


class Correct(Unlink):
    target_condition_id: UUID


class Target(Command):
    code: Code
    title: Name
    candidate_ids: Annotated[list[UUID], Field(min_length=1, max_length=100)]

    @model_validator(mode="after")
    def unique_candidates(self):
        if len(set(self.candidate_ids)) != len(self.candidate_ids):
            raise ValueError("duplicate_candidate")
        return self


class Merge(Change):
    targets: Annotated[list[Target], Field(min_length=1, max_length=1)]


class Split(Change):
    targets: Annotated[list[Target], Field(min_length=2, max_length=20)]


KINDS = {
    Candidate: "candidate",
    Create: "create",
    Link: "link",
    Unlink: "unlink",
    Correct: "correct",
    Merge: "merge",
    Split: "split",
}
ACTIONS = {
    kind: "capture.execute"
    if kind == "candidate"
    else "condition.create"
    if kind == "create"
    else "condition.change.apply"
    for kind in KINDS.values()
}


@dataclass(frozen=True)
class Operation:
    command: object
    kind: str
    target_id: UUID | None
    execution_id: UUID | None
    key: str = field(repr=False)
    fingerprint: str

    @classmethod
    def build(cls, command, key, target=None, execution=None):
        kind = KINDS.get(type(command))
        if (
            not kind
            or not isinstance(key, str)
            or not re.fullmatch(r"[!-~]{8,128}", key)
            or (kind in {"candidate", "unlink", "correct", "split"}) != isinstance(target, UUID)
            or (kind == "candidate") != isinstance(execution, UUID)
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        for value in (
            [command.candidate_key]
            if kind == "candidate"
            else [command.code]
            if kind == "create"
            else [t.code for t in command.targets]
            if kind in {"merge", "split"}
            else []
        ):
            if re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,63}", value) is None:
                raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        payload = {
            "version": "T053-v1",
            "kind": kind,
            "target": str(target) if target else None,
            "execution": str(execution) if execution else None,
            "body": command.model_dump(mode="json"),
        }
        return cls(
            command, kind, target, execution, key, hashlib.sha256(canonical(payload)).hexdigest()
        )
