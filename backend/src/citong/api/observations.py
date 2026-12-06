from uuid import UUID

from fastapi import APIRouter, Query, Request

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import VersionString, error_responses
from citong.api.observation_contracts import (
    ObservationCommandResponse,
    ObservationDifference,
    ObservationPage,
    ObservationResponse,
    SupplementRequirementsResponse,
)
from citong.modules.identity.authentication import AuthError
from citong.modules.observations.commands import (
    BindEvidence,
    CreateObservation,
    RequestSupplement,
    ReviseObservation,
    SubmitSupplement,
)

router = APIRouter(tags=["observations"])
EXEC = "/projects/{project_id}/inspections/{execution_id}"
BASE = EXEC + "/observations"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)


def service(request):
    value = getattr(request.app.state, "observations", None)
    if value is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    return value


@router.get(
    EXEC + "/versions/{version}/supplement-requirements",
    response_model=SupplementRequirementsResponse,
    responses=ERRORS,
)
def supplement_requirements(
    request: Request, project_id: UUID, execution_id: UUID, version: VersionString
):
    query(request, set())
    return service(request).supplement_requirements(
        token(request), project_id, execution_id, int(version), request_id=request_id(request)
    )


@router.get(
    BASE, response_model=ObservationPage, response_model_exclude_unset=True, responses=ERRORS
)
def listing(
    request: Request,
    project_id: UUID,
    execution_id: UUID,
    limit: int | None = Query(None, ge=1, le=100),
    cursor: str | None = Query(None, min_length=1, max_length=256),
):
    query(request, {"limit", "cursor"}, limit)
    return service(request).read(
        token(request), project_id, execution_id, limit=limit, cursor=cursor
    )


@router.get(BASE + "/{observation_id}", response_model=ObservationResponse, responses=ERRORS)
def detail(request: Request, project_id: UUID, execution_id: UUID, observation_id: UUID):
    query(request, set())
    return service(request).read(token(request), project_id, execution_id, identity=observation_id)


@router.get(
    BASE + "/{observation_id}/versions/{version}",
    response_model=ObservationResponse,
    responses=ERRORS,
)
def revision(
    request: Request,
    project_id: UUID,
    execution_id: UUID,
    observation_id: UUID,
    version: VersionString,
):
    query(request, set())
    return service(request).read(
        token(request), project_id, execution_id, identity=observation_id, version=int(version)
    )


@router.get(
    BASE + "/{observation_id}/differences/{from_version}/{to_version}",
    response_model=ObservationDifference,
    responses=ERRORS,
)
def difference(
    request: Request,
    project_id: UUID,
    execution_id: UUID,
    observation_id: UUID,
    from_version: VersionString,
    to_version: VersionString,
):
    query(request, set())
    return service(request).diff(
        token(request), project_id, execution_id, observation_id, int(from_version), int(to_version)
    )


@router.post(
    BASE,
    response_model=ObservationCommandResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 32768},
)
@request_body(max_bytes=32768)
def create(request: Request, project_id: UUID, execution_id: UUID, body: CreateObservation):
    query(request, set())
    return service(request).execute(
        token(request), project_id, execution_id, body, key(request), request_id=request_id(request)
    )


@router.post(
    BASE + "/{observation_id}/revisions",
    response_model=ObservationCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 32768},
)
@request_body(max_bytes=32768)
def revise(
    request: Request,
    project_id: UUID,
    execution_id: UUID,
    observation_id: UUID,
    body: ReviseObservation,
):
    query(request, set())
    return service(request).execute(
        token(request),
        project_id,
        execution_id,
        body,
        key(request),
        target=observation_id,
        request_id=request_id(request),
    )


@router.post(
    BASE + "/{observation_id}/evidence",
    response_model=ObservationCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 32768},
)
@request_body(max_bytes=32768)
def bind(
    request: Request, project_id: UUID, execution_id: UUID, observation_id: UUID, body: BindEvidence
):
    query(request, set())
    return service(request).execute(
        token(request),
        project_id,
        execution_id,
        body,
        key(request),
        target=observation_id,
        request_id=request_id(request),
    )


@router.post(
    EXEC + "/return-for-supplement",
    response_model=ObservationCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def return_for_supplement(
    request: Request, project_id: UUID, execution_id: UUID, body: RequestSupplement
):
    query(request, set())
    return service(request).execute(
        token(request), project_id, execution_id, body, key(request), request_id=request_id(request)
    )


@router.post(
    EXEC + "/supplement",
    response_model=ObservationCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 16384},
)
@request_body(max_bytes=16384)
def supplement(request: Request, project_id: UUID, execution_id: UUID, body: SubmitSupplement):
    query(request, set())
    return service(request).execute(
        token(request), project_id, execution_id, body, key(request), request_id=request_id(request)
    )


def install_observations(application):
    application.include_router(router, prefix="/api")
    for path, handler in (
        (BASE, create),
        (BASE + "/{observation_id}/revisions", revise),
        (BASE + "/{observation_id}/evidence", bind),
        (EXEC + "/return-for-supplement", return_for_supplement),
        (EXEC + "/supplement", supplement),
    ):
        register_request_body(application, "POST", "/api" + path, handler)
