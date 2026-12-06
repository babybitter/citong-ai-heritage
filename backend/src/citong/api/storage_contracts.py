from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.storage.commands import CommandModel, ImageQualityMarks

UploadState = Literal[
    "initialized",
    "receiving",
    "staged",
    "confirmed",
    "cancelled",
    "expired",
    "recoverable_failure",
    "rejected",
]


class UploadStatus(ResponseModel):
    upload_id: UUID
    version: VersionString
    state: UploadState
    expires_at: UtcTimestamp


class IngestedImage(ResponseModel):
    file_id: UUID | None
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    byte_length: Annotated[int, Field(strict=True, ge=1, le=20971520)]
    media_type: Literal["image/png", "image/jpeg", "image/webp"]
    width: Annotated[int, Field(strict=True, ge=1, le=16000)]
    height: Annotated[int, Field(strict=True, ge=1, le=16000)]
    exif_orientation: Annotated[int, Field(strict=True, ge=1, le=8)]


class ExifCaptureTime(ResponseModel):
    status: Literal[
        "not_inspected", "missing", "unreadable", "invalid", "offset_missing", "available"
    ]
    local_time: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")] | None
    captured_at: UtcTimestamp | None


class IngestionCaptureTime(ResponseModel):
    captured_at: UtcTimestamp | None
    capture_time_source: Literal["unknown", "exif", "manual"]
    time_certainty: Literal["unknown", "known", "estimated"]


QualityHint = Literal[
    "SHARPNESS_NOT_REVIEWED",
    "BLUR_REPORTED",
    "EXPOSURE_NOT_REVIEWED",
    "OVEREXPOSURE_REPORTED",
    "UNDEREXPOSURE_REPORTED",
    "SCALE_NOT_REVIEWED",
    "SCALE_ABSENT",
    "SCALE_UNCALIBRATED",
    "CAPTURE_TIME_UNKNOWN",
    "EXIF_TIMEZONE_MISSING",
    "EXIF_TIME_UNREADABLE",
    "GENERATED_FIXTURE_NOT_FIELD_CAPTURE",
]


class UploadIngestionResponse(ResponseModel):
    upload_id: UUID
    version: VersionString
    state: UploadState
    original: IngestedImage | None
    normalized: IngestedImage | None
    exif_time: ExifCaptureTime
    capture_time: IngestionCaptureTime
    capture_time_recorded: bool
    source_kind: Literal["user_provided", "generated_fixture", "field_record"]
    quality: ImageQualityMarks
    quality_source: Literal["manual_input"]
    hints: list[QualityHint] = Field(max_length=12)
    coordinate_convention: Literal["upright-normalized-0-1"]
    transform_version: Literal["exif-boundary-v1"]
    diagnosis: Literal["not_performed"]
    measurement_scope: Literal["pixels_or_relative_only"]


class InitializedResult(UploadStatus):
    state: Literal["initialized"]


class ConfirmedResult(ResponseModel):
    upload_id: UUID
    version: VersionString
    state: Literal["confirmed"]
    file_id: UUID
    capture_id: UUID
    file_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    byte_length: Annotated[int, Field(strict=True, ge=1, le=20971520)]
    byte_state: Literal["storage_confirmed"]
    observation_binding: Literal["not_performed"]


class CancelledResult(ResponseModel):
    upload_id: UUID
    version: VersionString
    state: Literal["cancelled"]


class CleanupResult(ResponseModel):
    upload_id: UUID
    version: VersionString
    state: Literal["cancelled", "expired", "recoverable_failure", "rejected"]
    cleanup_state: Literal["completed"]
    object_count: Annotated[int, Field(strict=True, ge=0)]


class UploadResponse(ResponseModel):
    operation_id: UUID
    result: InitializedResult | ConfirmedResult | CancelledResult | CleanupResult
    request_id: UUID


class PendingUpload(ResponseModel):
    operation_id: UUID
    state: Literal["in_progress"]
    request_id: UUID


class DownloadGrantRequest(CommandModel):
    capture_id: UUID


class DownloadGrantResponse(ResponseModel):
    grant_id: UUID
    token: Annotated[str, Field(strict=True, max_length=256)]
    expires_at: UtcTimestamp
    content_path: Annotated[str, Field(strict=True, pattern=r"^/api/projects/")]
