from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import error_responses
from citong.api.sop_instance_contracts import (
    AdvanceInstanceCommand,
    CreateInstanceCommand,
    EscalateInstanceCommand,
    HumanEscalateCommand,
    HumanPauseCommand,
    HumanReassignCommand,
    HumanSignCommand,
    HumanSupplementCommand,
    InstanceActionCommand,
    SopHumanDecisionPageResponse,
    SopHumanTodoPageResponse,
    SopInstanceEventPageResponse,
    SopInstancePageResponse,
    SopInstanceResponse,
    SopReplayResponse,
)
from citong.modules.identity.authentication import AuthError

BASE = "/projects/{project_id}/sop-instances"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)
router = APIRouter(tags=["sop-instances"])

InstanceStatusQuery = Literal[
    "running", "waiting_human", "paused", "failed", "completed", "cancelled", "escalated"
]


def service(request: Request):
    value = getattr(request.app.state, "sop_runtime", None)
    if value is None:
        raise AuthError("SOP_INSTANCE_UNAVAILABLE", 503)
    return value


@router.get(BASE, response_model=SopInstancePageResponse, responses=ERRORS)
def list_instances(
    request: Request,
    project_id: UUID,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, min_length=1, max_length=256),
    status: InstanceStatusQuery | None = None,
    template_id: UUID | None = None,
):
    query(request, {"limit", "cursor", "status", "template_id"}, limit)
    return service(request).listing(
        token(request),
        project_id,
        limit=limit,
        cursor=cursor,
        status=status,
        template_id=template_id,
        request_id=request_id(request),
    )


@router.post(BASE, response_model=SopInstanceResponse, status_code=201, responses=ERRORS)
@request_body(max_bytes=65536)
def create_instance(request: Request, project_id: UUID, body: CreateInstanceCommand):
    query(request, set())
    return service(request).create(
        token(request),
        project_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.get(BASE + "/{instance_id}", response_model=SopInstanceResponse, responses=ERRORS)
def instance_detail(request: Request, project_id: UUID, instance_id: UUID):
    query(request, set())
    return service(request).detail(
        token(request), project_id, instance_id, request_id=request_id(request)
    )


@router.get(
    BASE + "/{instance_id}/rule-replays", response_model=SopReplayResponse, responses=ERRORS
)
def rule_replays(request: Request, project_id: UUID, instance_id: UUID):
    query(request, set())
    return service(request).rule_replays(
        token(request), project_id, instance_id, request_id=request_id(request)
    )


@router.get(
    BASE + "/{instance_id}/events", response_model=SopInstanceEventPageResponse, responses=ERRORS
)
def instance_events(request: Request, project_id: UUID, instance_id: UUID):
    query(request, set())
    return service(request).events(
        token(request), project_id, instance_id, request_id=request_id(request)
    )


@router.post(BASE + "/{instance_id}/advance", response_model=SopInstanceResponse, responses=ERRORS)
@request_body(max_bytes=32768)
def advance_instance(
    request: Request, project_id: UUID, instance_id: UUID, body: AdvanceInstanceCommand
):
    query(request, set())
    return service(request).advance(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.post(BASE + "/{instance_id}/resume", response_model=SopInstanceResponse, responses=ERRORS)
@request_body(max_bytes=16384)
def resume_instance(
    request: Request, project_id: UUID, instance_id: UUID, body: InstanceActionCommand
):
    query(request, set())
    return service(request).resume(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.post(BASE + "/{instance_id}/retry", response_model=SopInstanceResponse, responses=ERRORS)
@request_body(max_bytes=16384)
def retry_instance(
    request: Request, project_id: UUID, instance_id: UUID, body: InstanceActionCommand
):
    query(request, set())
    return service(request).retry(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.post(BASE + "/{instance_id}/escalate", response_model=SopInstanceResponse, responses=ERRORS)
@request_body(max_bytes=16384)
def escalate_instance(
    request: Request, project_id: UUID, instance_id: UUID, body: EscalateInstanceCommand
):
    query(request, set())
    return service(request).escalate(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.post(BASE + "/{instance_id}/cancel", response_model=SopInstanceResponse, responses=ERRORS)
@request_body(max_bytes=16384)
def cancel_instance(
    request: Request, project_id: UUID, instance_id: UUID, body: InstanceActionCommand
):
    query(request, set())
    return service(request).cancel(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


def install_sop_instances(application):
    application.include_router(router, prefix="/api")
    for path, handler in (
        (BASE, create_instance),
        (BASE + "/{instance_id}/advance", advance_instance),
        (BASE + "/{instance_id}/resume", resume_instance),
        (BASE + "/{instance_id}/retry", retry_instance),
        (BASE + "/{instance_id}/escalate", escalate_instance),
        (BASE + "/{instance_id}/cancel", cancel_instance),
        (BASE + "/{instance_id}/human-reassign", reassign_human_step),
        (BASE + "/{instance_id}/human-pause", pause_human_step),
        (BASE + "/{instance_id}/human-supplement", supplement_human_step),
        (BASE + "/{instance_id}/human-sign", sign_human_step),
        (BASE + "/{instance_id}/human-escalate", escalate_human_step),
    ):
        register_request_body(application, "POST", "/api" + path, handler)


@router.get(
    "/projects/{project_id}/sop-human-todos",
    response_model=SopHumanTodoPageResponse,
    responses=ERRORS,
)
def list_human_todos(
    request: Request,
    project_id: UUID,
    limit: int = Query(default=50, ge=1, le=100),
    assignee_only: bool = False,
    overdue_only: bool = False,
):
    query(request, {"limit", "assignee_only", "overdue_only"}, limit)
    return service(request).human_todos(
        token(request),
        project_id,
        limit=limit,
        assignee_only=assignee_only,
        overdue_only=overdue_only,
        request_id=request_id(request),
    )


@router.get(
    BASE + "/{instance_id}/human-decisions",
    response_model=SopHumanDecisionPageResponse,
    responses=ERRORS,
)
def list_human_decisions(request: Request, project_id: UUID, instance_id: UUID):
    query(request, set())
    return service(request).human_decisions(
        token(request), project_id, instance_id, request_id=request_id(request)
    )


@router.post(
    BASE + "/{instance_id}/human-reassign",
    response_model=SopInstanceResponse,
    responses=ERRORS,
)
@request_body(max_bytes=16384)
def reassign_human_step(
    request: Request, project_id: UUID, instance_id: UUID, body: HumanReassignCommand
):
    query(request, set())
    return service(request).human_reassign(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.post(
    BASE + "/{instance_id}/human-pause",
    response_model=SopInstanceResponse,
    responses=ERRORS,
)
@request_body(max_bytes=16384)
def pause_human_step(
    request: Request, project_id: UUID, instance_id: UUID, body: HumanPauseCommand
):
    query(request, set())
    return service(request).human_pause(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.post(
    BASE + "/{instance_id}/human-supplement",
    response_model=SopInstanceResponse,
    responses=ERRORS,
)
@request_body(max_bytes=65536)
def supplement_human_step(
    request: Request, project_id: UUID, instance_id: UUID, body: HumanSupplementCommand
):
    query(request, set())
    return service(request).human_supplement(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.post(
    BASE + "/{instance_id}/human-sign",
    response_model=SopInstanceResponse,
    responses=ERRORS,
)
@request_body(max_bytes=65536)
def sign_human_step(request: Request, project_id: UUID, instance_id: UUID, body: HumanSignCommand):
    query(request, set())
    return service(request).human_sign(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )


@router.post(
    BASE + "/{instance_id}/human-escalate",
    response_model=SopInstanceResponse,
    responses=ERRORS,
)
@request_body(max_bytes=16384)
def escalate_human_step(
    request: Request, project_id: UUID, instance_id: UUID, body: HumanEscalateCommand
):
    query(request, set())
    return service(request).human_escalate(
        token(request),
        project_id,
        instance_id,
        body,
        key=key(request),
        request_id=request_id(request),
    )
