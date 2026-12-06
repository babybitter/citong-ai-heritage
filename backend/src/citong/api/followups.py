from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import VersionString, error_responses
from citong.modules.followups import contracts as models
from citong.modules.identity.authentication import AuthError

BASE = "/projects/{project_id}/followups"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)
router = APIRouter(tags=["followups"])


def service(request):
    value = getattr(request.app.state, "followups", None)
    if value is None:
        raise AuthError("FOLLOWUP_UNAVAILABLE", 503)
    return value


@router.get(BASE, response_model=models.FollowupPage, responses=ERRORS)
def followup_list(
    request: Request,
    project_id: UUID,
    overdue: bool = False,
    limit: int = 50,
    cursor: str | None = None,
    condition_id: UUID | None = None,
):
    query(request, {"limit", "cursor", "overdue", "condition_id"})
    return service(request).listing(
        token(request), project_id, overdue, limit, cursor, request_id(request), condition_id
    )


@router.get(BASE + "/{followup_id}", response_model=models.FollowupResponse, responses=ERRORS)
def followup_detail(request: Request, project_id: UUID, followup_id: UUID):
    query(request, set())
    return service(request).read(token(request), project_id, followup_id, None, request_id(request))


@router.get(
    BASE + "/{followup_id}/versions/{version}",
    response_model=models.FollowupResponse,
    responses=ERRORS,
)
def followup_version(request: Request, project_id: UUID, followup_id: UUID, version: VersionString):
    query(request, set())
    return service(request).read(
        token(request), project_id, followup_id, int(version), request_id(request)
    )


@router.get(
    BASE + "/{followup_id}/versions/{version}/evidence/{side}",
    response_model=models.FollowupComparison,
    responses=ERRORS,
)
def followup_comparison(
    request: Request,
    project_id: UUID,
    followup_id: UUID,
    version: VersionString,
    side: Literal["baseline", "feedback"],
):
    query(request, set())
    return service(request).comparison(
        token(request), project_id, followup_id, int(version), side, request_id(request)
    )


def execute(request, project, kind, target, body):
    query(request, set())
    return service(request).execute(
        token(request), project, kind, target, body, key(request), request_id(request)
    )


@router.post(
    BASE,
    response_model=models.FollowupCommandResponse,
    status_code=201,
    responses=ERRORS,
    openapi_extra={"x-body-budget-bytes": 65536},
)
@request_body(max_bytes=65536)
def create_followup(request: Request, project_id: UUID, body: models.CreateFollowup):
    return execute(request, project_id, "create", body.condition_id, body)


def action_handler(kind, command_model):
    @request_body(max_bytes=65536)
    def handler(request: Request, project_id: UUID, followup_id: UUID, body):
        return execute(request, project_id, kind, followup_id, body)

    handler.__name__ = "followup_" + kind
    handler.__annotations__["body"] = command_model
    return handler


commands = [(BASE, create_followup)]
for action, command in {
    "reassign": models.ReassignFollowup,
    "start": models.FollowupAction,
    "feedback": models.FollowupFeedback,
    "route": models.RouteFollowup,
    "accept": models.AcceptFollowup,
    "return": models.FollowupAction,
    "close": models.FollowupAction,
    "cancel": models.FollowupAction,
    "reopen": models.ReopenFollowup,
}.items():
    endpoint = action_handler(action, command)
    path = BASE + "/{followup_id}/" + action
    router.add_api_route(
        path,
        endpoint,
        methods=["POST"],
        response_model=models.FollowupCommandResponse,
        status_code=201 if action == "reopen" else 200,
        responses=ERRORS,
        openapi_extra={"x-body-budget-bytes": 65536},
    )
    commands.append((path, endpoint))


def install_followups(application):
    application.include_router(router, prefix="/api")
    for path, endpoint in commands:
        register_request_body(application, "POST", "/api" + path, endpoint)
