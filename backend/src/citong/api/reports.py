from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import HTMLResponse

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import VersionString, error_responses
from citong.api.periodic_report_contracts import (
    CreateReportBatch,
    ReportBatch,
    ReportBatchList,
    RetryReportBatch,
)
from citong.api.report_contracts import GenerateReport, ReportChange, ReportDocument, ReportPage
from citong.modules.identity.authentication import AuthError
from citong.modules.reports import batches
from citong.modules.reports.render import authorized_images, htmlreport

router = APIRouter(tags=["reports"])
BASE = "/projects/{project_id}/reports"
BATCH = "/projects/{project_id}/report-batches"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)


def svc(request):
    value = getattr(request.app.state, "reports", None)
    if value is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    return value


@router.get(BASE, response_model=ReportPage, responses=ERRORS)
def reports(
    request: Request,
    project_id: UUID,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None, min_length=1, max_length=256),
    published: bool = False,
):
    query(request, {"limit", "cursor", "published"}, limit)
    return svc(request).listing(token(request), project_id, limit, cursor, published)


@router.post(
    BASE,
    response_model=ReportDocument,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 524288},
)
@request_body(max_bytes=524288)
def generate_report(request: Request, project_id: UUID, body: GenerateReport):
    query(request, set())
    return svc(request).write(
        token(request), project_id, None, body, key(request), request_id(request)
    )


@router.get(BASE + "/{report_id}", response_model=ReportDocument, responses=ERRORS)
def latest_report(request: Request, project_id: UUID, report_id: UUID, published: bool = False):
    query(request, {"published"})
    return svc(request).read(token(request), project_id, report_id, published=published)


@router.get(
    BASE + "/{report_id}/versions/{version}", response_model=ReportDocument, responses=ERRORS
)
def report_version(
    request: Request,
    project_id: UUID,
    report_id: UUID,
    version: VersionString,
    published: bool = False,
):
    query(request, {"published"})
    return svc(request).read(
        token(request), project_id, report_id, int(version), published=published
    )


@router.get(BASE + "/{report_id}/versions", response_model=ReportPage, responses=ERRORS)
def report_history(
    request: Request,
    project_id: UUID,
    report_id: UUID,
    limit: int = Query(30, ge=1, le=100),
    before: VersionString | None = None,
    published: bool = False,
):
    query(request, {"limit", "before", "published"}, limit)
    return svc(request).history(
        token(request), project_id, report_id, limit, int(before) if before else None, published
    )


@router.post(
    BASE + "/{report_id}/commands",
    response_model=ReportDocument,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 524288},
)
@request_body(max_bytes=524288)
def change_report(request: Request, project_id: UUID, report_id: UUID, body: ReportChange):
    query(request, set())
    return svc(request).write(
        token(request), project_id, report_id, body, key(request), request_id(request)
    )


@router.get(
    BASE + "/{report_id}/versions/{version}/export", response_class=HTMLResponse, responses=ERRORS
)
def export_report(
    request: Request,
    project_id: UUID,
    report_id: UUID,
    version: VersionString,
    published: bool = False,
    include_images: bool = False,
):
    query(request, {"published", "include_images"})
    reports = svc(request)
    session = token(request)
    value = reports.read(
        session, project_id, report_id, int(version), published=published, export=True
    )
    images = None
    if include_images:
        images = authorized_images(
            getattr(request.app.state, "storage_downloads", None),
            session,
            project_id,
            value["snapshot"],
        )
        reports.read(session, project_id, report_id, int(version), published=published, export=True)
    return HTMLResponse(
        htmlreport(value, images),
        headers={
            "Content-Disposition": f'attachment; filename="{value["code"]}-v{version}.html"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox",
        },
    )


@router.get(BATCH, response_model=ReportBatchList, responses=ERRORS)
def report_batches(
    request: Request,
    project_id: UUID,
    limit: int = Query(30, ge=1, le=100),
    cursor: str | None = Query(None, min_length=1, max_length=256),
):
    query(request, {"limit", "cursor"}, limit)
    return batches.listing(svc(request), token(request), project_id, limit, cursor)


@router.get(BATCH + "/{batch_id}", response_model=ReportBatch, responses=ERRORS)
def report_batch(request: Request, project_id: UUID, batch_id: UUID):
    query(request, set())
    return batches.detail(svc(request), token(request), project_id, batch_id)


@router.post(BATCH, response_model=ReportBatch, status_code=201, responses=ERRORS)
@request_body(max_bytes=16384)
def create_batch(request: Request, project_id: UUID, body: CreateReportBatch):
    query(request, set())
    return batches.create(svc(request), token(request), project_id, body, key(request))


@router.post(BATCH + "/{batch_id}/retry", response_model=ReportBatch, responses=ERRORS)
@request_body(max_bytes=2048)
def retry_batch(request: Request, project_id: UUID, batch_id: UUID, body: RetryReportBatch):
    query(request, set())
    return batches.execute(
        svc(request), token(request), project_id, batch_id, body.ordinals, retry=True
    )


def install_reports(application):
    application.include_router(router, prefix="/api")
    for path, handler in (
        (BASE, generate_report),
        (BASE + "/{report_id}/commands", change_report),
        (BATCH, create_batch),
        (BATCH + "/{batch_id}/retry", retry_batch),
    ):
        register_request_body(application, "POST", "/api" + path, handler)
