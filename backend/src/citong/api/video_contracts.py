from typing import Any, Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictFloat, StrictInt, StrictStr

from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString
from citong.modules.video.models import (
    CancelExtractCommand,
    RegisterVideoCommand,
    SelectFramesCommand,
    StartExtractCommand,
)


class VideoAssetResponse(ResponseModel):
    id: UUID
    project_id: UUID
    point_id: UUID
    point_version: VersionString
    execution_id: UUID | None = None
    filename: StrictStr
    media_type: Literal["video/mp4", "video/quicktime"]
    byte_length: StrictInt
    sha256: StrictStr
    source_kind: Literal["field_record", "user_provided", "generated_fixture"]
    source_reference: StrictStr
    duration_seconds: StrictFloat | None = None
    width: StrictInt | None = None
    height: StrictInt | None = None
    codec_name: StrictStr | None = None
    is_vfr: StrictBool | None = None
    status: Literal["registered", "staged", "extracting", "extracted", "failed", "cancelled"]
    version: VersionString
    extraction_generation: StrictInt
    active_job_id: UUID | None = None
    last_error_code: StrictStr | None = None
    series_id: StrictStr
    sample_group_key: StrictStr
    candidate_count: StrictInt
    selected_count: StrictInt
    created_at: UtcTimestamp
    updated_at: UtcTimestamp


class VideoAssetPageResponse(ResponseModel):
    items: list[VideoAssetResponse] = Field(max_length=100)
    evaluated_at: UtcTimestamp


class VideoFrameResponse(ResponseModel):
    id: UUID
    video_id: UUID
    extraction_generation: StrictInt
    job_id: UUID
    frame_index: StrictInt
    timestamp_ms: StrictInt
    pts_seconds: StrictFloat
    media_type: Literal["image/png"]
    width: StrictInt
    height: StrictInt
    byte_length: StrictInt
    frame_sha256: StrictStr
    extraction_params: dict[str, Any]
    series_id: StrictStr
    sample_group_key: StrictStr
    status: Literal["candidate", "selected", "discarded"]
    created_at: UtcTimestamp


class VideoFramePageResponse(ResponseModel):
    video_id: UUID
    items: list[VideoFrameResponse]
    evaluated_at: UtcTimestamp


class VideoFrameSelectionResponse(ResponseModel):
    video: VideoAssetResponse
    selected_frame_ids: list[UUID]
    selection_ids: list[UUID]
    selected_frame_count: StrictInt
    independent_sample_group_count: StrictInt
    sample_group_keys: list[StrictStr]


class VideoSampleSummaryResponse(ResponseModel):
    project_id: UUID
    point_id: UUID | None = None
    candidate_frame_count: StrictInt
    selected_frame_count: StrictInt
    independent_sample_group_count: StrictInt
    series_ids: list[StrictStr]
    sample_group_keys: list[StrictStr]
    evaluated_at: UtcTimestamp


__all__ = [
    "CancelExtractCommand",
    "RegisterVideoCommand",
    "SelectFramesCommand",
    "StartExtractCommand",
    "VideoAssetPageResponse",
    "VideoAssetResponse",
    "VideoFramePageResponse",
    "VideoFrameResponse",
    "VideoFrameSelectionResponse",
    "VideoSampleSummaryResponse",
]
