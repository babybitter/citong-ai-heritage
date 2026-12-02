"""Read-only current-authorized audit metadata. There is no generic audit write/export API."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import Field

from citong.api.authentication import request_id, token
from citong.api.contracts import ResponseModel, UtcTimestamp, error_responses
from citong.api.projects import authorization
from citong.modules.audit.models import BusinessEvent
from citong.modules.audit.repository import AuditReader
from citong.modules.identity.authentication import AuthError

router = APIRouter()


class AuditEventResponse(BusinessEvent):
    event_id: UUID
    schema_version: Literal["T039-v1"]
    occurred_at: UtcTimestamp


class AuditPageResponse(ResponseModel):
    items: list[AuditEventResponse] = Field(max_length=100)
    next_cursor: str | None = Field(max_length=64)
    evaluated_at: UtcTimestamp


def query(request, limit, correlation_id, operation_id, run_id):
    if any(
        key not in {"limit", "cursor", "correlation_id", "operation_id", "run_id"}
        or len(request.query_params.getlist(key)) != 1
        for key in request.query_params
    ) or request.query_params.get("limit", str(limit)) != str(limit):
        raise AuthError("REQUEST_VALIDATION_FAILED", 422)
    return {
        k: v
        for k, v in {
            "correlation_id": correlation_id,
            "operation_id": operation_id,
            "run_id": run_id,
        }.items()
        if v is not None
    }


@router.get(
    "/projects/{project_id}/audit-events",
    response_model=AuditPageResponse,
    responses=error_responses(401, 403, 404, 413, 422, 500, 503),
    tags=["audit"],
)
def project_events(
    project_id: UUID,
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, min_length=1, max_length=64),
    correlation_id: UUID | None = None,
    operation_id: UUID | None = None,
    run_id: UUID | None = None,
):
    filters = query(request, limit, correlation_id, operation_id, run_id)
    return AuditReader(authorization(request)).project_page(
        token(request),
        project_id,
        request_id=request_id(request),
        limit=limit,
        cursor=cursor,
        filters=filters,
    )


@router.get(
    "/platform/security-audit-events",
    response_model=AuditPageResponse,
    responses=error_responses(401, 403, 413, 422, 500, 503),
    tags=["audit"],
)
def platform_events(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, min_length=1, max_length=64),
    correlation_id: UUID | None = None,
    operation_id: UUID | None = None,
    run_id: UUID | None = None,
):
    filters = query(request, limit, correlation_id, operation_id, run_id)
    return AuditReader(authorization(request)).platform_page(
        token(request), request_id=request_id(request), limit=limit, cursor=cursor, filters=filters
    )
