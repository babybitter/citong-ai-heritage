from uuid import UUID

from fastapi import APIRouter, Query, Request

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import error_responses
from citong.api.job_contracts import (
    CancelJobCommand,
    JobDetailResponse,
    JobEventPageResponse,
    JobPageResponse,
    JobResponse,
    RetryJobCommand,
    SubmitJobCommand,
)
from citong.modules.identity.authentication import AuthError
from citong.modules.jobs.models import JobStatus

BASE = "/projects/{project_id}/jobs"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)
router = APIRouter(tags=["jobs"])


def service(request: Request):
    value = getattr(request.app.state, "jobs", None)
    if value is None:
        raise AuthError("JOB_UNAVAILABLE", 503)
    return value


@router.get(BASE, response_model=JobPageResponse, responses=ERRORS)
def list_jobs(
    request: Request,
    project_id: UUID,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, min_length=1, max_length=256),
    status: JobStatus | None = None,
):
    query(request, {"limit", "cursor", "status"}, limit)
    return service(request).listing(
        token(request),
        project_id,
        limit=limit,
        cursor=cursor,
        status=status,
        request_id=request_id(request),
    )


@router.post(BASE, response_model=JobResponse, status_code=201, responses=ERRORS)
@request_body(max_bytes=65536)
def submit_job(request: Request, project_id: UUID, body: SubmitJobCommand):
    query(request, set())
    return service(request).submit(
        token(request),
        project_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.get(BASE + "/{job_id}", response_model=JobDetailResponse, responses=ERRORS)
def job_detail(request: Request, project_id: UUID, job_id: UUID):
    query(request, set())
    return service(request).detail(
        token(request), project_id, job_id, request_id=request_id(request)
    )


@router.get(BASE + "/{job_id}/events", response_model=JobEventPageResponse, responses=ERRORS)
def job_events(request: Request, project_id: UUID, job_id: UUID):
    query(request, set())
    return service(request).events(
        token(request), project_id, job_id, request_id=request_id(request)
    )


@router.post(BASE + "/{job_id}/cancel", response_model=JobResponse, responses=ERRORS)
@request_body(max_bytes=16384)
def cancel_job(request: Request, project_id: UUID, job_id: UUID, body: CancelJobCommand):
    query(request, set())
    return service(request).cancel(
        token(request),
        project_id,
        job_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.post(BASE + "/{job_id}/retry", response_model=JobResponse, responses=ERRORS)
@request_body(max_bytes=16384)
def retry_job(request: Request, project_id: UUID, job_id: UUID, body: RetryJobCommand):
    query(request, set())
    return service(request).retry(
        token(request),
        project_id,
        job_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


def install_jobs(application):
    application.include_router(router, prefix="/api")
    for path, handler in (
        (BASE, submit_job),
        (BASE + "/{job_id}/cancel", cancel_job),
        (BASE + "/{job_id}/retry", retry_job),
    ):
        register_request_body(application, "POST", "/api" + path, handler)
