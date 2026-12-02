"""Minimal current-project discovery; this does not create placeholder business routes."""

from uuid import UUID

from fastapi import APIRouter, Query, Request

from citong.api.authentication import token
from citong.api.contracts import CapabilitiesResponse, ProjectPageResponse, error_responses
from citong.modules.identity.authentication import AuthError

router = APIRouter()


def authorization(request):
    instance = getattr(request.app.state, "authorization", None)
    if instance is None:
        raise AuthError("AUTHORIZATION_UNAVAILABLE", 503)
    return instance


@router.get(
    "/projects",
    response_model=ProjectPageResponse,
    responses=error_responses(401, 403, 413, 422, 500, 503),
    tags=["projects"],
)
def project_list(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100, description="Page size; server clamps nothing."),
    cursor: str | None = Query(
        default=None,
        min_length=1,
        max_length=256,
        description="Omit for first page; opaque account-bound cursor. Sort: immutable project UUID ascending.",
    ),
):
    if any(
        key not in {"limit", "cursor"} or len(request.query_params.getlist(key)) != 1
        for key in request.query_params
    ) or request.query_params.get("limit", str(limit)) != str(limit):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    return authorization(request).projects(token(request), limit=limit, cursor=cursor)


@router.get(
    "/projects/{project_id}/capabilities",
    response_model=CapabilitiesResponse,
    responses=error_responses(401, 403, 404, 413, 422, 500, 503),
    tags=["projects"],
)
def project_capabilities(project_id: UUID, request: Request):
    if request.query_params:
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    return authorization(request).capabilities(token(request), project_id)
