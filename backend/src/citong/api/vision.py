from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import Field

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import ResponseModel, error_responses
from citong.modules.assets.commands import Command, Note
from citong.modules.identity.authentication import AuthError

BASE = "/projects/{project_id}/vision"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)
router = APIRouter(tags=["vision"])
Mode = Literal["manual", "crack-ch-linear-v1", "crack-ch-linear-wide-gray-v1"]


class ModelSelection(ResponseModel):
    version: int
    selected: Mode


class SelectionEvent(ModelSelection):
    prior: Mode
    reason: str
    created_at: datetime
    actor_id: UUID


class ModelRegistry(ResponseModel):
    current: ModelSelection
    research_enabled: bool
    model: dict
    models: list[dict]
    history: list[SelectionEvent]


class Switch(Command):
    selected: Mode
    expected_version: Annotated[int, Field(strict=True, ge=0, le=9007199254740991)]
    reason: Note


class VisualCandidate(ResponseModel):
    job_id: UUID
    capture_id: UUID
    evidence_file_id: UUID
    selection_version: int
    result: dict
    created_at: datetime
    workflow_version: str | None = None
    stages: list[dict] | None = None
    reading: dict | None = None


class VisionJob(ResponseModel):
    id: UUID
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    version: str
    error: str | None


class CandidatePage(ResponseModel):
    items: list[VisualCandidate]
    runs: list[VisionJob]


def service(req):
    result = getattr(req.app.state, "vision", None)
    if result is None:
        raise AuthError("JOB_UNAVAILABLE", 503)
    return result


@router.get(BASE + "/models", response_model=ModelRegistry, responses=ERRORS)
def models(request: Request, project_id: UUID):
    query(request, set())
    return service(request).registry(token(request), project_id, request_id(request))


@router.post(BASE + "/models/select", response_model=ModelSelection, responses=ERRORS)
@request_body(max_bytes=8192)
def select_model(request: Request, project_id: UUID, body: Switch):
    query(request, set())
    return service(request).switch(
        token(request), project_id, body, key(request), request_id(request)
    )


@router.get(
    BASE + "/captures/{capture_id}/candidates", response_model=CandidatePage, responses=ERRORS
)
def candidates(request: Request, project_id: UUID, capture_id: UUID):
    query(request, set())
    return service(request).candidates(token(request), project_id, capture_id, request_id(request))


def install_vision(app):
    app.include_router(router, prefix="/api")
    register_request_body(app, "POST", "/api" + BASE + "/models/select", select_model)
