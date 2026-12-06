import asyncio
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from starlette.concurrency import run_in_threadpool

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import error_responses, version_string
from citong.api.video_contracts import (
    CancelExtractCommand,
    RegisterVideoCommand,
    SelectFramesCommand,
    StartExtractCommand,
    VideoAssetPageResponse,
    VideoAssetResponse,
    VideoFramePageResponse,
    VideoFrameSelectionResponse,
    VideoSampleSummaryResponse,
)
from citong.modules.identity.authentication import AuthError
from citong.modules.video.models import DEFAULT_MAX_VIDEO_BYTES

BASE = "/projects/{project_id}/videos"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)
router = APIRouter(tags=["videos"])

FrameStatusQuery = Literal["candidate", "selected", "discarded"]


def service(request: Request):
    value = getattr(request.app.state, "videos", None)
    if value is None:
        raise AuthError("VIDEO_EXTENSION_UNAVAILABLE", 503)
    return value


def _version_header(request: Request) -> int:
    vals = request.headers.getlist("X-Video-Version")
    if len(vals) != 1 or not vals[0]:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    try:
        return int(version_string(vals[0]))
    except ValueError:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None


@router.get(BASE, response_model=VideoAssetPageResponse, responses=ERRORS)
def list_videos(
    request: Request,
    project_id: UUID,
    limit: int = Query(default=50, ge=1, le=100),
    point_id: UUID | None = None,
):
    query(request, {"limit", "point_id"}, limit)
    return service(request).listing(
        token(request), project_id, limit=limit, point_id=point_id, request_id=request_id(request)
    )


@router.get(BASE + "/sample-summary", response_model=VideoSampleSummaryResponse, responses=ERRORS)
def video_sample_summary(request: Request, project_id: UUID, point_id: UUID | None = None):
    query(request, {"point_id"})
    return service(request).sample_summary(
        token(request), project_id, point_id=point_id, request_id=request_id(request)
    )


@router.post(BASE, response_model=VideoAssetResponse, status_code=201, responses=ERRORS)
@request_body(max_bytes=16384)
def register_video(request: Request, project_id: UUID, body: RegisterVideoCommand):
    query(request, set())
    return service(request).register_video(
        token(request), project_id, body, key=key(request), request_id=request_id(request)
    )


@router.get(BASE + "/{video_id}", response_model=VideoAssetResponse, responses=ERRORS)
def video_detail(request: Request, project_id: UUID, video_id: UUID):
    query(request, set())
    return service(request).detail(
        token(request), project_id, video_id, request_id=request_id(request)
    )


@router.put(
    BASE + "/{video_id}/content",
    response_model=VideoAssetResponse,
    responses=ERRORS,
    openapi_extra={
        "x-body-budget-bytes": DEFAULT_MAX_VIDEO_BYTES,
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
                "video/mp4": {"schema": {"type": "string", "format": "binary"}},
                "video/quicktime": {"schema": {"type": "string", "format": "binary"}},
            },
        },
    },
)
@request_body(
    max_bytes=DEFAULT_MAX_VIDEO_BYTES,
    media_types=("application/octet-stream", "video/mp4", "video/quicktime"),
    streaming=True,
)
async def upload_video_content(request: Request, project_id: UUID, video_id: UUID):
    query(request, set())
    svc = service(request)
    svc._require_enabled()
    expected_version = _version_header(request)
    chunks: list[bytes] = []
    total = 0
    limit = svc.limits.max_bytes
    async with asyncio.timeout(30):
        async for chunk in request.stream():
            total += len(chunk)
            if total > limit:
                raise AuthError("VIDEO_SIZE_EXCEEDED", 413)
            chunks.append(chunk)
    return await run_in_threadpool(
        svc.stage_video_bytes,
        token(request),
        project_id,
        video_id,
        b"".join(chunks),
        expected_version=expected_version,
        request_id=request_id(request),
    )


@router.post(BASE + "/{video_id}/extract", response_model=VideoAssetResponse, responses=ERRORS)
@request_body(max_bytes=16384)
def start_extract(request: Request, project_id: UUID, video_id: UUID, body: StartExtractCommand):
    query(request, set())
    return service(request).start_extract(
        token(request), project_id, video_id, body, key=key(request), request_id=request_id(request)
    )


@router.post(BASE + "/{video_id}/cancel", response_model=VideoAssetResponse, responses=ERRORS)
@request_body(max_bytes=16384)
def cancel_extract(request: Request, project_id: UUID, video_id: UUID, body: CancelExtractCommand):
    query(request, set())
    return service(request).cancel_extract(
        token(request), project_id, video_id, body, key=key(request), request_id=request_id(request)
    )


@router.get(BASE + "/{video_id}/frames", response_model=VideoFramePageResponse, responses=ERRORS)
def list_video_frames(
    request: Request,
    project_id: UUID,
    video_id: UUID,
    status: FrameStatusQuery | None = None,
):
    query(request, {"status"})
    return service(request).list_frames(
        token(request), project_id, video_id, status=status, request_id=request_id(request)
    )


@router.post(
    BASE + "/{video_id}/select-frames", response_model=VideoFrameSelectionResponse, responses=ERRORS
)
@request_body(max_bytes=32768)
def select_video_frames(
    request: Request, project_id: UUID, video_id: UUID, body: SelectFramesCommand
):
    query(request, set())
    return service(request).select_frames(
        token(request), project_id, video_id, body, key=key(request), request_id=request_id(request)
    )


def install_videos(application):
    application.include_router(router, prefix="/api")
    for method, path, handler in (
        ("POST", BASE, register_video),
        ("PUT", BASE + "/{video_id}/content", upload_video_content),
        ("POST", BASE + "/{video_id}/extract", start_extract),
        ("POST", BASE + "/{video_id}/cancel", cancel_extract),
        ("POST", BASE + "/{video_id}/select-frames", select_video_frames),
    ):
        register_request_body(application, method, "/api" + path, handler)
