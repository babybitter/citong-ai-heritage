import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import UTC
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from citong.api.contracts import UtcTimestamp, VersionString
from citong.modules.storage.core import StorageFault

Text = Annotated[str, Field(strict=True, min_length=1, max_length=1000)]
ReferenceText = Annotated[str, Field(strict=True, min_length=1, max_length=256)]
Digest = Annotated[str, Field(strict=True, pattern=r"^[a-f0-9]{64}$")]
Size = Annotated[StrictInt, Field(ge=1, le=20971520)]


class CommandModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExactReference(CommandModel):
    project_id: UUID
    object_kind: Annotated[str, Field(strict=True, pattern=r"^[a-z][a-z0-9_]{0,31}$")]
    object_id: UUID
    version: VersionString


class ImageQualityMarks(CommandModel):
    model_config = ConfigDict(
        json_schema_extra={
            "description": "Human-reported usability only; presence of a scale is not calibration."
        }
    )

    sharpness: Literal["unknown", "clear", "blurred"] = "unknown"
    exposure: Literal["unknown", "usable", "overexposed", "underexposed"] = "unknown"
    scale: Literal["unknown", "absent", "present"] = "unknown"
    note: Annotated[str, Field(strict=True, max_length=500)] | None = None


class CaptureMetadata(CommandModel):
    captured_at: UtcTimestamp | None
    capture_time_source: Literal["unknown", "exif", "manual"]
    time_certainty: Literal["unknown", "known", "estimated"]
    privacy_reference: ReferenceText
    authorization_reference: ReferenceText
    retention_basis_reference: ReferenceText
    limitations: Annotated[str, Field(strict=True, min_length=1, max_length=2000)]
    quality: ImageQualityMarks | None = None

    @model_validator(mode="after")
    def time_pair(self):
        unknown = self.capture_time_source == "unknown" or self.time_certainty == "unknown"
        if (
            self.captured_at is None
            and not (self.capture_time_source == self.time_certainty == "unknown")
        ) or (self.captured_at is not None and unknown):
            raise ValueError("capture_time_pair_invalid")
        return self


class InitializeUpload(CommandModel):
    context_ref: ExactReference
    asset_ref: ExactReference
    expected_sha256: Digest
    byte_length: Size
    media_type: Literal["image/png", "image/jpeg", "image/webp"]
    capture_metadata: CaptureMetadata
    reason: Text

    @model_validator(mode="after")
    def project_pair(self):
        if self.context_ref.project_id != self.asset_ref.project_id:
            raise ValueError("project_reference_mismatch")
        return self


class ConfirmUpload(CommandModel):
    expected_upload_version: VersionString
    expected_sha256: Digest
    byte_length: Size
    reason: Text


class CancelUpload(CommandModel):
    expected_upload_version: VersionString
    reason: Text


def canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf8")


@dataclass(frozen=True)
class OperationRequest:
    method: str
    route: str
    payload_json: bytes = field(repr=False)
    key: str = field(repr=False)
    fingerprint: str
    canonical_version: str = "T037-v1"

    @classmethod
    def for_command(cls, method, route, command, key):
        if (
            method != "POST"
            or not isinstance(route, str)
            or not route.startswith("/api/projects/")
            or "?" in route
            or "#" in route
            or "\\" in route
            or not isinstance(command, (InitializeUpload, ConfirmUpload, CancelUpload))
            or not isinstance(key, str)
            or not re.fullmatch(r"[!-~]{8,128}", key)
        ):
            raise StorageFault("UPLOAD_COMMAND_INVALID")
        body = command.model_dump(mode="json")
        if isinstance(command, InitializeUpload) and command.capture_metadata.quality is None:
            body["capture_metadata"].pop("quality", None)
        if isinstance(command, InitializeUpload) and command.capture_metadata.captured_at:
            body["capture_metadata"]["captured_at"] = (
                command.capture_metadata.captured_at.astimezone(UTC).isoformat(
                    timespec="microseconds"
                )
            )
        payload = canonical_json(body)
        fingerprint = hashlib.sha256(
            canonical_json(
                {
                    "version": "T037-v1",
                    "method": method,
                    "route": route,
                    "action": "capture.execute",
                    "payload": body,
                }
            )
        ).hexdigest()
        return cls(method, route, payload, key, fingerprint)

    def payload(self):
        return json.loads(self.payload_json)
