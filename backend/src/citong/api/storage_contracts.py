"""Implemented T040 route DTOs. No statement of field truth or professional approval."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.storage.commands import CommandModel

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
