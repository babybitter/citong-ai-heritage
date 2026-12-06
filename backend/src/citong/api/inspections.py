from uuid import UUID

from fastapi import APIRouter, Query, Request

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import VersionString, error_responses
from citong.api.inspection_contracts import (
    ExecutionCommandResponse,
    ExecutionPageResponse,
    ExecutionResponse,
    PlanCommandResponse,
    PlanPageResponse,
    PlanResponse,
)
from citong.modules.identity.authentication import AuthError
from citong.modules.inspections.commands import (
    AssignInspection,
    CancelInspection,
    CreatePlan,
    RevisePlan,
    StartInspection,
    SubmitInspection,
)

router = APIRouter(tags=["inspections"])
BASE = "/projects/{project_id}/inspection-plans"
EXEC = "/projects/{project_id}/inspections"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)


def service(request):
    result = getattr(request.app.state, "inspections", None)
    if result is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    return result


@router.get(BASE, response_model=PlanPageResponse, responses=ERRORS)
def plans(
    request: Request,
    project_id: UUID,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None, max_length=128),
):
    query(request, {"limit", "cursor"}, limit)
    return service(request).page(
        token(request), project_id, limit=limit, cursor=cursor, request_id=request_id(request)
    )


@router.get(EXEC, response_model=ExecutionPageResponse, responses=ERRORS)
def executions(
    request: Request,
    project_id: UUID,
    limit: int = Query(50, ge=1, le=100),
    cursor: str | None = Query(None, max_length=128),
):
    query(request, {"limit", "cursor"}, limit)
    return service(request).page(
        token(request),
        project_id,
        execution=True,
        limit=limit,
        cursor=cursor,
        request_id=request_id(request),
    )


@router.get(BASE + "/{plan_id}", response_model=PlanResponse, responses=ERRORS)
def plan(request: Request, project_id: UUID, plan_id: UUID):
    query(request, set())
    return service(request).detail(
        token(request), project_id, plan_id, request_id=request_id(request)
    )


@router.get(BASE + "/{plan_id}/versions/{version}", response_model=PlanResponse, responses=ERRORS)
def plan_version(request: Request, project_id: UUID, plan_id: UUID, version: VersionString):
    query(request, set())
    return service(request).detail(
        token(request), project_id, plan_id, version=int(version), request_id=request_id(request)
    )


@router.get(EXEC + "/{execution_id}", response_model=ExecutionResponse, responses=ERRORS)
def execution(request: Request, project_id: UUID, execution_id: UUID):
    query(request, set())
    return service(request).detail(
        token(request), project_id, execution_id, execution=True, request_id=request_id(request)
    )


@router.get(
    EXEC + "/{execution_id}/versions/{version}", response_model=ExecutionResponse, responses=ERRORS
)
def execution_version(
    request: Request, project_id: UUID, execution_id: UUID, version: VersionString
):
    query(request, set())
    return service(request).detail(
        token(request),
        project_id,
        execution_id,
        execution=True,
        version=int(version),
        request_id=request_id(request),
    )


@router.post(
    BASE,
    response_model=PlanCommandResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 32768},
)
@request_body(max_bytes=32768)
def create(request: Request, project_id: UUID, body: CreatePlan):
    query(request, set())
    return service(request).execute(
        token(request), project_id, body, key(request), request_id=request_id(request)
    )


@router.post(
    BASE + "/{plan_id}/revisions",
    response_model=PlanCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 32768},
)
@request_body(max_bytes=32768)
def revise(request: Request, project_id: UUID, plan_id: UUID, body: RevisePlan):
    query(request, set())
    return service(request).execute(
        token(request),
        project_id,
        body,
        key(request),
        target_id=plan_id,
        request_id=request_id(request),
    )


@router.post(
    BASE + "/{plan_id}/start",
    response_model=ExecutionCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def start(request: Request, project_id: UUID, plan_id: UUID, body: StartInspection):
    query(request, set())
    return service(request).execute(
        token(request),
        project_id,
        body,
        key(request),
        target_id=plan_id,
        request_id=request_id(request),
    )


@router.post(
    EXEC + "/{execution_id}/assign",
    response_model=ExecutionCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def assign(request: Request, project_id: UUID, execution_id: UUID, body: AssignInspection):
    query(request, set())
    return service(request).execute(
        token(request),
        project_id,
        body,
        key(request),
        target_id=execution_id,
        request_id=request_id(request),
    )


@router.post(
    EXEC + "/{execution_id}/cancel",
    response_model=ExecutionCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def cancel(request: Request, project_id: UUID, execution_id: UUID, body: CancelInspection):
    query(request, set())
    return service(request).execute(
        token(request),
        project_id,
        body,
        key(request),
        target_id=execution_id,
        request_id=request_id(request),
    )


@router.post(
    EXEC + "/{execution_id}/submit",
    response_model=ExecutionCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 32768},
)
@request_body(max_bytes=32768)
def submit(request: Request, project_id: UUID, execution_id: UUID, body: SubmitInspection):
    query(request, set())
    return service(request).execute(
        token(request),
        project_id,
        body,
        key(request),
        target_id=execution_id,
        request_id=request_id(request),
    )


def install_inspections(application):
    application.include_router(router, prefix="/api")
    for path, handler in (
        (BASE, create),
        (BASE + "/{plan_id}/revisions", revise),
        (BASE + "/{plan_id}/start", start),
        (EXEC + "/{execution_id}/assign", assign),
        (EXEC + "/{execution_id}/cancel", cancel),
        (EXEC + "/{execution_id}/submit", submit),
    ):
        register_request_body(application, "POST", "/api" + path, handler)
