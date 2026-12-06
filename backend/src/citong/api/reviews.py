from uuid import UUID

from fastapi import APIRouter, Request

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import VersionString, error_responses
from citong.api.review_contracts import (
    ObservationReviewPage,
    ReviewCommandResponse,
    ReviewDecisionResponse,
    ReviewEvidencePage,
    ReviewPage,
    ReviewResponse,
    RiskConclusions,
)
from citong.modules.identity.authentication import AuthError
from citong.modules.reviews import conclusions, reads, workbench
from citong.modules.reviews.commands import (
    Accept,
    AssignCondition,
    AssignInspection,
    Decide,
    Dispute,
    Reassign,
    RequestEvidence,
    SecondOpinion,
)

router = APIRouter(tags=["reviews"])
BASE = "/projects/{project_id}"
REVIEWS = BASE + "/reviews"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)


def service(request):
    value = getattr(request.app.state, "reviews", None)
    if value is None:
        raise AuthError("REVIEW_UNAVAILABLE", 503)
    return value


def execute(request, project, body, target=None):
    query(request, set())
    return service(request).execute(
        token(request), project, body, key(request), target=target, request_id=request_id(request)
    )


@router.get(
    BASE + "/inspections/{execution_id}/observations/{observation_id}/versions/{version}/reviews",
    response_model=ObservationReviewPage,
    responses=ERRORS,
)
def observation_history(
    request: Request,
    project_id: UUID,
    execution_id: UUID,
    observation_id: UUID,
    version: VersionString,
    limit: int = 50,
    cursor: str | None = None,
):
    query(request, {"limit", "cursor"})
    return reads.observation_history(
        service(request),
        token(request),
        project_id,
        execution_id,
        observation_id,
        int(version),
        limit=limit,
        cursor=cursor,
    )


@router.get(REVIEWS, response_model=ReviewPage, responses=ERRORS)
def listing(request: Request, project_id: UUID, limit: int = 50, cursor: str | None = None):
    query(request, {"limit", "cursor"})
    return reads.listing(service(request), token(request), project_id, limit=limit, cursor=cursor)


@router.get(REVIEWS + "/{review_id}", response_model=ReviewResponse, responses=ERRORS)
def detail(request: Request, project_id: UUID, review_id: UUID):
    query(request, set())
    return reads.read(service(request), token(request), project_id, review_id)


@router.get(
    REVIEWS + "/{review_id}/versions/{version}", response_model=ReviewResponse, responses=ERRORS
)
def revision(request: Request, project_id: UUID, review_id: UUID, version: VersionString):
    query(request, set())
    return reads.read(service(request), token(request), project_id, review_id, version=int(version))


@router.get(
    REVIEWS
    + "/{review_id}/versions/{review_version}/observations/{observation_id}/versions/{version}/evidence",
    response_model=ReviewEvidencePage,
    responses=ERRORS,
)
def evidence(
    request: Request,
    project_id: UUID,
    review_id: UUID,
    review_version: VersionString,
    observation_id: UUID,
    version: VersionString,
    limit: int = 50,
    cursor: str | None = None,
):
    query(request, {"limit", "cursor"})
    return workbench.source(
        service(request),
        token(request),
        project_id,
        review_id,
        int(review_version),
        observation_id,
        int(version),
        limit,
        cursor,
    )


@router.get(
    REVIEWS + "/{review_id}/decisions/{decision_id}",
    response_model=ReviewDecisionResponse,
    responses=ERRORS,
)
def decision(request: Request, project_id: UUID, review_id: UUID, decision_id: UUID):
    query(request, set())
    return reads.read(
        service(request), token(request), project_id, review_id, decision_id=decision_id
    )


@router.post(
    BASE + "/inspections/{execution_id}/reviews",
    response_model=ReviewCommandResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def assign_inspection(
    request: Request, project_id: UUID, execution_id: UUID, body: AssignInspection
):
    return execute(request, project_id, body, execution_id)


@router.post(
    BASE + "/condition-reviews",
    response_model=ReviewCommandResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def assign_condition(request: Request, project_id: UUID, body: AssignCondition):
    return execute(request, project_id, body)


@router.post(
    REVIEWS + "/{review_id}/accept",
    response_model=ReviewCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def accept(request: Request, project_id: UUID, review_id: UUID, body: Accept):
    return execute(request, project_id, body, review_id)


@router.post(
    REVIEWS + "/{review_id}/decisions",
    response_model=ReviewCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def decide(request: Request, project_id: UUID, review_id: UUID, body: Decide):
    return execute(request, project_id, body, review_id)


@router.post(
    REVIEWS + "/{review_id}/request-evidence",
    response_model=ReviewCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def request_evidence(request: Request, project_id: UUID, review_id: UUID, body: RequestEvidence):
    return execute(request, project_id, body, review_id)


@router.post(
    REVIEWS + "/{review_id}/reassign",
    response_model=ReviewCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def reassign(request: Request, project_id: UUID, review_id: UUID, body: Reassign):
    return execute(request, project_id, body, review_id)


@router.post(
    REVIEWS + "/{review_id}/disputes",
    response_model=ReviewCommandResponse,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def dispute(request: Request, project_id: UUID, review_id: UUID, body: Dispute):
    return execute(request, project_id, body, review_id)


@router.post(
    REVIEWS + "/{review_id}/second-opinion",
    response_model=ReviewCommandResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def second_opinion(request: Request, project_id: UUID, review_id: UUID, body: SecondOpinion):
    return execute(request, project_id, body, review_id)


CONCLUSIONS = (
    REVIEWS
    + "/{review_id}/versions/{review_version}/observations/{observation_id}/versions/{version}/conclusions"
)


@router.get(CONCLUSIONS, response_model=RiskConclusions, responses=ERRORS)
def risk_conclusions(
    request: Request,
    project_id: UUID,
    review_id: UUID,
    review_version: VersionString,
    observation_id: UUID,
    version: VersionString,
):
    query(request, set())
    return conclusions.read(
        service(request),
        token(request),
        project_id,
        review_id,
        int(review_version),
        observation_id,
        int(version),
    )


@router.get(CONCLUSIONS + "/export", response_model=RiskConclusions, responses=ERRORS)
def export_risk(
    request: Request,
    project_id: UUID,
    review_id: UUID,
    review_version: VersionString,
    observation_id: UUID,
    version: VersionString,
):
    query(request, set())
    return conclusions.read(
        service(request),
        token(request),
        project_id,
        review_id,
        int(review_version),
        observation_id,
        int(version),
        export=True,
    )


def install_reviews(application):
    application.include_router(router, prefix="/api")
    for path, handler in (
        (BASE + "/inspections/{execution_id}/reviews", assign_inspection),
        (BASE + "/condition-reviews", assign_condition),
        (REVIEWS + "/{review_id}/accept", accept),
        (REVIEWS + "/{review_id}/decisions", decide),
        (REVIEWS + "/{review_id}/request-evidence", request_evidence),
        (REVIEWS + "/{review_id}/reassign", reassign),
        (REVIEWS + "/{review_id}/disputes", dispute),
        (REVIEWS + "/{review_id}/second-opinion", second_opinion),
    ):
        register_request_body(application, "POST", "/api" + path, handler)
