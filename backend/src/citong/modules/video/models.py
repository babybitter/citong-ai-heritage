from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from citong.api.contracts import VersionString

ALLOWED_VIDEO_EXTENSIONS = frozenset({".mp4", ".mov"})
ALLOWED_VIDEO_MEDIA_TYPES = frozenset({"video/mp4", "video/quicktime"})
DEFAULT_MAX_VIDEO_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_DURATION_SECONDS = 120.0
DEFAULT_MAX_FRAMES = 60
DEFAULT_MIN_INTERVAL_SECONDS = 0.2


class VideoFault(ValueError):
    def __init__(self, code: str, status: int = 422):
        self.code = code
        self.status = status
        super().__init__(code)


@dataclass(frozen=True)
class VideoLimits:
    max_bytes: int = DEFAULT_MAX_VIDEO_BYTES
    max_duration_seconds: float = DEFAULT_MAX_DURATION_SECONDS
    max_frames: int = DEFAULT_MAX_FRAMES
    min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS
    ffmpeg_timeout_seconds: float = 30.0


@dataclass(frozen=True)
class ExtractedFrameArtifact:
    frame_index: int
    timestamp_ms: int
    pts_seconds: float
    media_type: str
    width: int
    height: int
    byte_length: int
    sha256: str
    temp_path: Path
    source_is_vfr: bool


class VideoDto(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RegisterVideoCommand(VideoDto):
    point_id: UUID
    point_version: VersionString
    execution_id: UUID | None = None
    filename: Annotated[str, Field(min_length=5, max_length=128)]
    media_type: Literal["video/mp4", "video/quicktime"]
    byte_length: Annotated[int, Field(ge=1, le=DEFAULT_MAX_VIDEO_BYTES)]
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
    source_kind: Literal["field_record", "user_provided", "generated_fixture"] = "field_record"
    source_reference: Annotated[str, Field(min_length=1, max_length=256)]
    reason: Annotated[str, Field(min_length=1, max_length=500)]

    @field_validator("filename")
    @classmethod
    def check_filename(cls, v: str) -> str:
        clean = v.strip()
        if not clean or "/" in clean or "\\" in clean or ".." in clean:
            raise ValueError("invalid_video_filename")
        ext = Path(clean).suffix.lower()
        if ext not in ALLOWED_VIDEO_EXTENSIONS:
            raise ValueError("unsupported_video_extension")
        return clean

    @field_validator("source_reference", "reason")
    @classmethod
    def nonblank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("must_be_nonblank")
        return s


class StartExtractCommand(VideoDto):
    expected_version: VersionString
    interval_seconds: Annotated[float, Field(ge=0.2, le=60.0)] = 5.0
    max_frames: Annotated[int, Field(ge=1, le=DEFAULT_MAX_FRAMES)] = 24
    reason: Annotated[str, Field(min_length=1, max_length=500)]

    @field_validator("reason")
    @classmethod
    def nonblank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("must_be_nonblank")
        return s


class SelectFramesCommand(VideoDto):
    expected_version: VersionString
    frame_ids: Annotated[list[UUID], Field(min_length=1, max_length=20)]
    point_id: UUID
    execution_id: UUID | None = None
    observation_id: UUID | None = None
    reason: Annotated[str, Field(min_length=1, max_length=500)]

    @field_validator("frame_ids")
    @classmethod
    def unique_frames(cls, v: list[UUID]) -> list[UUID]:
        if len(set(v)) != len(v):
            raise ValueError("duplicate_frame_ids")
        return v

    @field_validator("reason")
    @classmethod
    def nonblank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("must_be_nonblank")
        return s


class CancelExtractCommand(VideoDto):
    expected_version: VersionString
    reason: Annotated[str, Field(min_length=1, max_length=500)]

    @field_validator("reason")
    @classmethod
    def nonblank(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("must_be_nonblank")
        return s
