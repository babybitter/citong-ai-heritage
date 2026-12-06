import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictInt,
    field_validator,
    model_validator,
)

from citong.api.contracts import VersionString
from citong.modules.identity.authentication import AuthError

Name = Annotated[str, Field(strict=True, min_length=1, max_length=200, pattern=r".*\S.*")]
Note = Annotated[str, Field(strict=True, min_length=1, max_length=2000, pattern=r".*\S.*")]
Reference = Annotated[str, Field(strict=True, min_length=1, max_length=256, pattern=r".*\S.*")]
Kind = Literal["site", "building", "component", "point"]
Status = Literal["draft", "active", "inactive", "archived"]


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AssetFields(Command):
    name: Name
    status: Status = "draft"
    parent_id: UUID | None = None
    parent_version: VersionString | None = None
    location_description: Note | None = None
    recapture_requirements: Note | None = None
    source_reference: Reference
    reason: Note

    @model_validator(mode="after")
    def parent_pair(self):
        if (self.parent_id is None) != (self.parent_version is None):
            raise ValueError("asset_parent_pair_required")
        return self


class CreateAsset(AssetFields):
    code: Annotated[str, Field(strict=True, pattern=r"^[A-Z0-9][A-Z0-9_-]{1,63}$")]
    kind: Kind
    place_id: UUID | None = None

    @field_validator("code")
    @classmethod
    def exact_code(cls, value):
        if re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{1,63}", value) is None:
            raise ValueError("canonical_code_required")
        return value


class ReviseAsset(AssetFields):
    expected_version: VersionString


class ImportRow(Command):
    row_number: Annotated[StrictInt, Field(ge=1, le=1000000)]
    data: dict[str, JsonValue]


class ImportAssets(Command):
    rows: Annotated[list[ImportRow], Field(min_length=1, max_length=100)]
    reason: Note

    @model_validator(mode="after")
    def unique_rows(self):
        if len({r.row_number for r in self.rows}) != len(self.rows):
            raise ValueError("duplicate_import_row_number")
        return self


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


@dataclass(frozen=True)
class AssetOperation:
    command: CreateAsset | ReviseAsset | ImportAssets
    target_id: UUID | None
    key: str = field(repr=False)
    fingerprint: str

    @classmethod
    def build(cls, command, key, target_id=None):
        if (
            not isinstance(command, (CreateAsset, ReviseAsset, ImportAssets))
            or not isinstance(key, str)
            or not re.fullmatch(r"[!-~]{8,128}", key)
        ):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        if isinstance(command, ReviseAsset) != isinstance(target_id, UUID):
            raise AuthError("REQUEST_VALIDATION_FAILED", 422)
        payload = {
            "version": "T045-v1",
            "type": type(command).__name__,
            "target": str(target_id) if target_id else None,
            "body": command.model_dump(mode="json"),
        }
        return cls(command, target_id, key, hashlib.sha256(canonical(payload)).hexdigest())
