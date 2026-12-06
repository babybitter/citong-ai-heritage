from uuid import UUID

from fastapi import APIRouter, Request

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.condition_contracts import (
    ActiveLinks,
    CandidateSource,
    ConditionCommandResponse,
    ConditionEventPage,
    ConditionEventResponse,
    ConditionPage,
    ConditionResponse,
    LinkResponse,
)
from citong.api.contracts import VersionString, error_responses
from citong.modules.conditions.commands import (
    Candidate,
    Correct,
    Create,
    Link,
    Merge,
    Split,
    Unlink,
)
from citong.modules.identity.authentication import AuthError

router = APIRouter(tags=["conditions"])
BASE = "/projects/{project_id}"
CONDITIONS = BASE + "/conditions"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)


def service(request):
    value = getattr(request.app.state, "conditions", None)
    if value is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    return value


def execute(request, project, body, target=None, execution=None):
    query(request, set())
    return service(request).execute(
        token(request),
        project,
        body,
        key(request),
        target=target,
        execution=execution,
        request_id=request_id(request),
    )


@router.get(CONDITIONS, response_model=ConditionPage, responses=ERRORS)
def listing(
    request: Request,
    project_id: UUID,
    component_id: UUID,
    limit: int = 50,
    cursor: str | None = None,
):
    query(request, {"component_id", "limit", "cursor"})
    return service(request).listing(
        token(request), project_id, component_id, limit=limit, cursor=cursor
    )


@router.get(CONDITIONS + "/{condition_id}", response_model=ConditionResponse, responses=ERRORS)
def detail(request: Request, project_id: UUID, condition_id: UUID):
    query(request, set())
    return service(request).read(token(request), project_id, "condition", condition_id)


@router.get(
    CONDITIONS + "/{condition_id}/versions/{version}",
    response_model=ConditionResponse,
    responses=ERRORS,
)
def revision(request: Request, project_id: UUID, condition_id: UUID, version: VersionString):
    query(request, set())
    return service(request).read(
        token(request), project_id, "condition", condition_id, int(version)
    )


@router.get(CONDITIONS + "/{condition_id}/links", response_model=ActiveLinks, responses=ERRORS)
def active_links(request: Request, project_id: UUID, condition_id: UUID):
    query(request, set())
    return service(request).active_links(token(request), project_id, condition_id)


@router.get(
    CONDITIONS + "/{condition_id}/events", response_model=ConditionEventPage, responses=ERRORS
)
def history(
    request: Request,
    project_id: UUID,
    condition_id: UUID,
    limit: int = 50,
    cursor: str | None = None,
):
    query(request, {"limit", "cursor"})
    return service(request).history(
        token(request), project_id, condition_id, limit=limit, cursor=cursor
    )


@router.get(
    BASE + "/condition-candidates/{candidate_id}", response_model=CandidateSource, responses=ERRORS
)
def candidate_source(request: Request, project_id: UUID, candidate_id: UUID):
    query(request, set())
    return service(request).candidate_source(token(request), project_id, candidate_id)


@router.get(
    BASE + "/condition-links/{link_id}/versions/{version}",
    response_model=LinkResponse,
    responses=ERRORS,
)
def link_revision(request: Request, project_id: UUID, link_id: UUID, version: VersionString):
    query(request, set())
    return service(request).read(token(request), project_id, "link", link_id, int(version))


@router.get(
    BASE + "/condition-events/{event_id}", response_model=ConditionEventResponse, responses=ERRORS
)
def event(request: Request, project_id: UUID, event_id: UUID):
    query(request, set())
    return service(request).read(token(request), project_id, "event", event_id)


@router.post(
    BASE + "/inspections/{execution_id}/observations/{observation_id}/candidates",
    response_model=ConditionCommandResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def candidate(
    request: Request, project_id: UUID, execution_id: UUID, observation_id: UUID, body: Candidate
):
    return execute(request, project_id, body, observation_id, execution_id)


@router.post(
    CONDITIONS,
    response_model=ConditionCommandResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def create(request: Request, project_id: UUID, body: Create):
    return execute(request, project_id, body)


@router.post(
    BASE + "/condition-links",
    response_model=ConditionCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def link(request: Request, project_id: UUID, body: Link):
    return execute(request, project_id, body)


@router.post(
    BASE + "/condition-links/{link_id}/unlink",
    response_model=ConditionCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def unlink(request: Request, project_id: UUID, link_id: UUID, body: Unlink):
    return execute(request, project_id, body, link_id)


@router.post(
    BASE + "/condition-links/{link_id}/correct",
    response_model=ConditionCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def correct(request: Request, project_id: UUID, link_id: UUID, body: Correct):
    return execute(request, project_id, body, link_id)


@router.post(
    CONDITIONS + "/merge",
    response_model=ConditionCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def merge(request: Request, project_id: UUID, body: Merge):
    return execute(request, project_id, body)


@router.post(
    CONDITIONS + "/{condition_id}/split",
    response_model=ConditionCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def split(request: Request, project_id: UUID, condition_id: UUID, body: Split):
    return execute(request, project_id, body, condition_id)


def install_conditions(application):
    application.include_router(router, prefix="/api")
    for path, handler in (
        (BASE + "/inspections/{execution_id}/observations/{observation_id}/candidates", candidate),
        (CONDITIONS, create),
        (BASE + "/condition-links", link),
        (BASE + "/condition-links/{link_id}/unlink", unlink),
        (BASE + "/condition-links/{link_id}/correct", correct),
        (CONDITIONS + "/merge", merge),
        (CONDITIONS + "/{condition_id}/split", split),
    ):
        register_request_body(application, "POST", "/api" + path, handler)
