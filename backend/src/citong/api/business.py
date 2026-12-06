from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import Field, model_validator

from citong.api.assets import query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import ResponseModel, VersionString, error_responses
from citong.api.followups import service as followups
from citong.modules.assets.commands import Command, Note
from citong.modules.identity import administration as admin
from citong.modules.identity.authentication import AuthError
from citong.modules.identity.models import MembershipStatus, ProjectRole
from citong.modules.reviews.case_library import search

BASE = "/projects/{project_id}"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)
router = APIRouter(tags=["project-business"])


class Case(ResponseModel):
    title: str
    condition_id: UUID
    condition_version: VersionString
    review_id: UUID
    review_version: VersionString
    decision_id: UUID
    followup_id: UUID
    followup_version: VersionString
    sample_snapshot_id: UUID
    sample_hashes: list[str]
    material: str
    component: str
    environment: str
    matches: list[str]
    differences: list[str]
    review_state: Literal["confirmed", "corrected"]
    followup_state: Literal["professionally_checked", "closed"]
    outcome: str
    rights_reference: str
    valid_until: datetime


class CasePage(ResponseModel):
    project_id: UUID
    evaluated_at: datetime
    items: list[Case]


@router.get(BASE + "/cases", response_model=CasePage, responses=ERRORS)
def list_cases(
    request: Request,
    project_id: UUID,
    material: str = Query(min_length=1, max_length=160, pattern=r".*\S.*"),
    component: str = Query(default="", max_length=160),
    environment: str = Query(default="", max_length=160),
):
    query(request, {"material", "component", "environment"})
    return search(
        followups(request),
        token(request),
        project_id,
        material.strip(),
        component.strip(),
        environment.strip(),
        request_id(request),
    )


class Member(ResponseModel):
    member_id: UUID
    account_id: UUID
    display_name: str
    version: VersionString
    status: MembershipStatus
    role_codes: list[ProjectRole]
    explicit_actions: list[str]
    changed_by_account_id: UUID
    reason: str
    created_at: datetime
    editable: bool


class Members(ResponseModel):
    project_id: UUID
    items: list[Member]


class MemberChange(Command):
    expected_version: VersionString
    status: MembershipStatus
    roles: list[ProjectRole] = Field(min_length=1, max_length=5)
    reason: Note

    @model_validator(mode="after")
    def distinct_roles(self):
        if len(set(self.roles)) != len(self.roles):
            raise ValueError("duplicate_role")
        return self


Templates = Literal["inspection-reading-template-v1", "inspection-measurement-template-v1"]


class SettingsChange(Command):
    expected_version: str = Field(pattern=r"^(0|[1-9][0-9]{0,17})$")
    selected: Templates
    reason: Note


class Revision(ResponseModel):
    version: VersionString


class SettingEvent(ResponseModel):
    version: VersionString
    previous: Templates
    selected: Templates
    reason: str
    actor_id: UUID
    created_at: datetime


class Configuration(ResponseModel):
    project_id: UUID
    version: str
    selected: Templates
    history: list[SettingEvent]


def authorization(request):
    value = getattr(request.app.state, "authorization", None)
    if value is None:
        raise AuthError("AUTH_UNAVAILABLE", 503)
    return value


MEMBERS = BASE + "/administration/members"
SETTINGS = BASE + "/administration/settings"


@router.get(MEMBERS, response_model=Members, responses=ERRORS)
def list_members(request: Request, project_id: UUID):
    query(request, set())
    return admin.members(authorization(request), token(request), project_id, request_id(request))


@router.get(MEMBERS + "/{member_id}/history", response_model=Members, responses=ERRORS)
def member_history(request: Request, project_id: UUID, member_id: UUID):
    query(request, set())
    return admin.member_history(
        authorization(request), token(request), project_id, member_id, request_id(request)
    )


@router.post(MEMBERS + "/{member_id}", response_model=Revision, responses=ERRORS)
@request_body(max_bytes=8192)
def change_member(request: Request, project_id: UUID, member_id: UUID, body: MemberChange):
    query(request, set())
    return admin.change_member(
        authorization(request), token(request), project_id, member_id, body, request_id(request)
    )


@router.get(SETTINGS, response_model=Configuration, responses=ERRORS)
def get_settings(request: Request, project_id: UUID):
    query(request, set())
    return admin.configuration(
        authorization(request), token(request), project_id, request_id(request)
    )


@router.post(SETTINGS, response_model=Revision, responses=ERRORS)
@request_body(max_bytes=8192)
def change_settings(request: Request, project_id: UUID, body: SettingsChange):
    query(request, set())
    return admin.change_configuration(
        authorization(request), token(request), project_id, body, request_id(request)
    )


def install_business(app):
    app.include_router(router, prefix="/api")
    for path, handler in [(MEMBERS + "/{member_id}", change_member), (SETTINGS, change_settings)]:
        register_request_body(app, "POST", "/api" + path, handler)
