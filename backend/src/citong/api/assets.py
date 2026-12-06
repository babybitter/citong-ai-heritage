from uuid import UUID

from fastapi import APIRouter, Query, Request

from citong.api.asset_contracts import (
    AssetCommandResponse,
    AssetImportResponse,
    AssetPageResponse,
    AssetResponse,
)
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import VersionString, error_responses
from citong.modules.assets.commands import CreateAsset, ImportAssets, Kind, ReviseAsset, Status
from citong.modules.identity.authentication import AuthError

router = APIRouter(tags=["assets"])
BASE = "/projects/{project_id}/assets"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)


def service(request):
    value = getattr(request.app.state, "assets", None)
    if value is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    return value


def query(request, allowed, limit=None):
    if any(
        k not in allowed or len(request.query_params.getlist(k)) != 1 for k in request.query_params
    ) or (limit is not None and request.query_params.get("limit", str(limit)) != str(limit)):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)


def key(request):
    values = request.headers.getlist("Idempotency-Key")
    if len(values) != 1:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    return values[0]


@router.get(BASE, response_model=AssetPageResponse, responses=ERRORS)
def assets(
    request: Request,
    project_id: UUID,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, min_length=1, max_length=128),
    kind: Kind | None = None,
    status: Status | None = None,
    parent_id: UUID | None = None,
):
    query(request, {"limit", "cursor", "kind", "status", "parent_id"}, limit)
    return service(request).page(
        token(request),
        project_id,
        limit=limit,
        cursor=cursor,
        kind=kind,
        status=status,
        parent_id=parent_id,
        request_id=request_id(request),
    )


@router.post(
    BASE,
    response_model=AssetCommandResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def create(request: Request, project_id: UUID, body: CreateAsset):
    query(request, set())
    return service(request).execute(
        token(request), project_id, body, key(request), request_id=request_id(request)
    )


@router.post(
    BASE + "/import",
    response_model=AssetImportResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 262144},
)
@request_body(max_bytes=262144)
def import_assets(request: Request, project_id: UUID, body: ImportAssets):
    query(request, set())
    return service(request).execute(
        token(request), project_id, body, key(request), request_id=request_id(request)
    )


@router.get(BASE + "/{asset_id}", response_model=AssetResponse, responses=ERRORS)
def detail(request: Request, project_id: UUID, asset_id: UUID):
    query(request, set())
    return service(request).detail(
        token(request), project_id, asset_id, request_id=request_id(request)
    )


@router.post(
    BASE + "/{asset_id}/revisions",
    response_model=AssetCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def revise(request: Request, project_id: UUID, asset_id: UUID, body: ReviseAsset):
    query(request, set())
    return service(request).execute(
        token(request),
        project_id,
        body,
        key(request),
        asset_id=asset_id,
        request_id=request_id(request),
    )


@router.get(BASE + "/{asset_id}/versions", response_model=AssetPageResponse, responses=ERRORS)
def history(
    request: Request,
    project_id: UUID,
    asset_id: UUID,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, min_length=1, max_length=128),
):
    query(request, {"limit", "cursor"}, limit)
    return service(request).page(
        token(request),
        project_id,
        asset_id=asset_id,
        limit=limit,
        cursor=cursor,
        request_id=request_id(request),
    )


@router.get(BASE + "/{asset_id}/versions/{version}", response_model=AssetResponse, responses=ERRORS)
def exact(request: Request, project_id: UUID, asset_id: UUID, version: VersionString):
    query(request, set())
    return service(request).detail(
        token(request), project_id, asset_id, version=int(version), request_id=request_id(request)
    )


def install_assets(application):
    application.include_router(router, prefix="/api")
    for path, handler in (
        (BASE, create),
        (BASE + "/import", import_assets),
        (BASE + "/{asset_id}/revisions", revise),
    ):
        register_request_body(application, "POST", "/api" + path, handler)
