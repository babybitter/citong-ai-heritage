"""Same-origin storage routes; unregistered real context defaults to unavailable."""

import asyncio
import hashlib
import tempfile
from pathlib import Path
from uuid import UUID

from anyio import CancelScope
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from citong.api.authentication import (
    error_response,
    register_request_body,
    request_body,
    request_id,
    token,
)
from citong.api.contracts import error_responses, version_string
from citong.api.storage_contracts import (
    DownloadGrantRequest,
    DownloadGrantResponse,
    PendingUpload,
    UploadResponse,
    UploadStatus,
)
from citong.api.storage_errors import public_storage_code
from citong.modules.identity.authentication import AuthError
from citong.modules.storage.commands import CancelUpload, ConfirmUpload, InitializeUpload
from citong.modules.storage.core import ReceivedBytes, StorageFault

router = APIRouter()
BASE = "/projects/{project_id}/uploads"
ERRORS = error_responses(401, 403, 404, 409, 410, 413, 415, 422, 503)


def _service(request, kind="uploads"):
    instance = getattr(request.app.state, "storage_" + kind, None)
    if instance is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    return instance


def _header(request, name):
    values = request.headers.getlist(name)
    if len(values) != 1 or not values[0] or len(values[0]) > 256:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    return values[0]


def _no_query(request):
    if request.query_params:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)


def _operation(response, status=201):
    pending = "result" not in response
    model = PendingUpload if pending else UploadResponse
    return JSONResponse(
        model.model_validate(response).model_dump(mode="json"),
        status_code=202 if pending else status,
        headers={"Retry-After": "2"} if pending else {},
    )


@router.post(
    BASE,
    response_model=UploadResponse,
    status_code=201,
    responses={**ERRORS, 202: {"model": PendingUpload}},
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def initialize(project_id: UUID, body: InitializeUpload, request: Request):
    _no_query(request)
    result = _service(request).initialize(
        token(request),
        project_id,
        body,
        _header(request, "Idempotency-Key"),
        request_id=request_id(request),
    )
    return _operation(result)


@router.get(BASE + "/{upload_id}", response_model=UploadStatus, responses=ERRORS)
def status(project_id: UUID, upload_id: UUID, request: Request):
    _no_query(request)
    return _service(request).status(
        token(request), project_id, upload_id, request_id=request_id(request)
    )


@router.put(
    BASE + "/{upload_id}/content",
    status_code=204,
    response_class=Response,
    responses=ERRORS,
    openapi_extra={
        "x-body-budget-bytes": 20971520,
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        },
    },
)
@request_body(max_bytes=20971520, media_types=("application/octet-stream",), streaming=True)
async def content(project_id: UUID, upload_id: UUID, request: Request):
    _no_query(request)
    try:
        version = int(version_string(_header(request, "X-Upload-Version")))
    except ValueError:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422) from None
    service = _service(request)
    session = token(request)
    rid = request_id(request)
    lease = await run_in_threadpool(
        service.begin_receive, session, project_id, upload_id, version, request_id=rid
    )
    owned = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w+b",
            prefix="citong-http-owned-",
            suffix=".bin",
            dir=service.store.spool_directory,
            delete=False,
        ) as stream:
            owned = Path(stream.name)
            digest = hashlib.sha256()
            size = 0
            # Total receive time is bounded; the 120s durable attempt lease is
            # distinct and still checked after decode/object IO.
            async with asyncio.timeout(30):
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > lease.expectation.byte_length or size > lease.expectation.max_bytes:
                        raise StorageFault("UPLOAD_SIZE_EXCEEDED")
                    digest.update(chunk)
                    await run_in_threadpool(stream.write, chunk)
            if size != lease.expectation.byte_length:
                raise StorageFault("UPLOAD_SIZE_MISMATCH")
            if digest.hexdigest() != lease.expectation.sha256:
                raise StorageFault("UPLOAD_HASH_MISMATCH")
        await run_in_threadpool(
            service.stage_received,
            session,
            lease,
            ReceivedBytes(owned, digest.hexdigest(), size),
            request_id=rid,
        )
        return Response(status_code=204)
    except BaseException as error:
        # A cancelled transport must leave the durable attempt fenced for retry.
        # The exact temporary path is removed even if recording failure is unavailable.
        with CancelScope(shield=True):
            await run_in_threadpool(service.abandon_receive, lease)
        if isinstance(error, TimeoutError):
            raise StorageFault("UPLOAD_ATTEMPT_FENCED") from None
        raise
    finally:
        if owned is not None:
            owned.unlink(missing_ok=True)


@router.post(
    BASE + "/{upload_id}/confirm",
    response_model=UploadResponse,
    status_code=201,
    responses={**ERRORS, 202: {"model": PendingUpload}},
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def confirm(project_id: UUID, upload_id: UUID, body: ConfirmUpload, request: Request):
    _no_query(request)
    return _operation(
        _service(request).confirm(
            token(request),
            project_id,
            upload_id,
            body,
            _header(request, "Idempotency-Key"),
            request_id=request_id(request),
        )
    )


@router.post(
    BASE + "/{upload_id}/cancel",
    response_model=UploadResponse,
    responses={**ERRORS, 202: {"model": PendingUpload}},
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def cancel(project_id: UUID, upload_id: UUID, body: CancelUpload, request: Request):
    _no_query(request)
    return _operation(
        _service(request).cancel(
            token(request),
            project_id,
            upload_id,
            body,
            _header(request, "Idempotency-Key"),
            request_id=request_id(request),
        ),
        200,
    )


@router.post(
    BASE + "/{upload_id}/cleanup",
    response_model=UploadResponse,
    responses={**ERRORS, 202: {"model": PendingUpload}},
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def cleanup(project_id: UUID, upload_id: UUID, body: CancelUpload, request: Request):
    _no_query(request)
    return _operation(
        _service(request).cleanup(
            token(request),
            project_id,
            upload_id,
            body,
            _header(request, "Idempotency-Key"),
            request_id=request_id(request),
        ),
        200,
    )


@router.post(
    "/projects/{project_id}/evidence/{file_id}/download-grants",
    response_model=DownloadGrantResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def grant(project_id: UUID, file_id: UUID, body: DownloadGrantRequest, request: Request):
    _no_query(request)
    return _service(request, "downloads").issue(
        token(request), project_id, file_id, body.capture_id, request_id=request_id(request)
    )


class OwnedDownloadResponse(StreamingResponse):
    def __init__(self, owner, stream, *, status_code, headers):
        super().__init__(stream, status_code=status_code, headers=headers)
        self.owner = owner
        self.content_stream = stream

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with CancelScope(shield=True):
                await run_in_threadpool(self.content_stream.close)
                await run_in_threadpool(self.owner.__exit__, None, None, None)


@router.get(
    "/projects/{project_id}/download-grants/{grant_id}/content",
    response_class=Response,
    responses={
        **ERRORS,
        416: error_responses(416)[416],
        200: {"content": {"image/png": {}, "image/jpeg": {}, "image/webp": {}}},
        206: {"description": "Verified single byte range"},
    },
)
@router.head(
    "/projects/{project_id}/download-grants/{grant_id}/content",
    response_class=Response,
    responses={**ERRORS, 416: error_responses(416)[416]},
)
async def download(project_id: UUID, grant_id: UUID, request: Request):
    _no_query(request)
    ranges = request.headers.getlist("Range")
    if len(ranges) > 1:
        raise StorageFault("DOWNLOAD_RANGE_INVALID")
    owner = _service(request, "downloads").verified_content(
        token(request),
        project_id,
        grant_id,
        _header(request, "X-Download-Token"),
        request_id=request_id(request),
        range_header=ranges[0] if ranges else None,
    )
    status_code, headers, stream = await run_in_threadpool(owner.__enter__)
    if request.method == "HEAD":
        await run_in_threadpool(owner.__exit__, None, None, None)
        return Response(status_code=status_code, headers=headers)
    return OwnedDownloadResponse(owner, stream, status_code=status_code, headers=headers)


async def storage_error(request, exc):
    return await error_response(request, AuthError(public_storage_code(exc.code), 503))


def install_storage(application):
    application.include_router(router, prefix="/api")
    for method, path, handler in (
        ("POST", BASE, initialize),
        ("PUT", BASE + "/{upload_id}/content", content),
        ("POST", BASE + "/{upload_id}/confirm", confirm),
        ("POST", BASE + "/{upload_id}/cancel", cancel),
        ("POST", BASE + "/{upload_id}/cleanup", cleanup),
        ("POST", "/projects/{project_id}/evidence/{file_id}/download-grants", grant),
    ):
        register_request_body(application, method, "/api" + path, handler)
    application.add_exception_handler(StorageFault, storage_error)
