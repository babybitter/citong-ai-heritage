from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import Field

from citong.api.assets import query
from citong.api.authentication import register_request_body, request_body, token
from citong.api.contracts import ResponseModel, UtcTimestamp, error_responses
from citong.modules.followups.contracts import FollowupState
from citong.modules.identity.authentication import AuthError
from citong.modules.notifications.followup_statistics import followup_statistics
from citong.modules.notifications.inbox import PersonalWork

router = APIRouter(tags=["personal-work"])
BASE = "/projects/{project_id}"
ERRORS = error_responses(401, 403, 404, 422, 503)
Kind = Literal["inspection", "expert_review", "followup"]
Bucket = Literal["inspection", "expert_review", "followup", "overdue"]


class WorkRow(ResponseModel):
    resource_kind: Kind
    resource_id: UUID
    state: str
    title: str
    due_at: UtcTimestamp | None


class WorkTotals(ResponseModel):
    inspection: int
    expert_review: int
    followup: int
    overdue: int


class WorkPage(ResponseModel):
    project_id: UUID
    evaluated_at: UtcTimestamp
    totals: WorkTotals
    excluded_demonstration: bool
    items: list[WorkRow] = Field(max_length=30)
    next_cursor: UUID | None


class CoverageRow(ResponseModel):
    plan_id: UUID
    plan_version: str
    plan_name: str
    execution_id: UUID
    point_id: UUID
    point_version: str
    point_name: str
    due_at: UtcTimestamp
    execution_state: str
    included: bool
    submitted: bool
    overdue_unsubmitted: bool
    coverage: bool | None
    reason: str


class CoverageExclusions(ResponseModel):
    demonstration_project: bool
    demonstration_points: int


class InspectionReviewRow(ResponseModel):
    review_id: UUID
    review_version: str
    execution_id: UUID
    state: Literal[
        "assigned",
        "in_review",
        "confirmed",
        "corrected",
        "false_positive",
        "needs_evidence",
        "disputed",
    ]


class FollowupStatisticsRow(ResponseModel):
    followup_id: UUID
    version: str
    point_name: str
    purpose: Literal["recapture", "remeasure"]
    state: FollowupState
    original_due: UtcTimestamp
    current_due: UtcTimestamp
    overdue: bool
    reopened_round: bool
    visible_successor: bool
    has_baseline: bool
    has_feedback: bool


class FollowupStatistics(ResponseModel):
    project_id: UUID
    window_start: UtcTimestamp
    window_end: UtcTimestamp
    as_of: UtcTimestamp
    excluded_demonstration_project: bool
    rows: list[FollowupStatisticsRow]
    denominator: int
    closed: int
    overdue: int
    paired: int


@router.get(BASE + "/statistics/followups", response_model=FollowupStatistics, responses=ERRORS)
def read_followup_statistics(
    request: Request, project_id: UUID, start: UtcTimestamp, end: UtcTimestamp
):
    query(request, {"start", "end"})
    return followup_statistics(service(request), token(request), project_id, start, end)


class InspectionReviewWorkload(ResponseModel):
    rows: list[InspectionReviewRow]
    pending: int


class InspectionStatistics(ResponseModel):
    project_id: UUID
    window_start: UtcTimestamp
    window_end: UtcTimestamp
    as_of: UtcTimestamp
    query_version: str
    numerator: int | None
    denominator: int
    submitted: int
    confirmed: int
    unassessed: int
    excluded: CoverageExclusions
    rows: list[CoverageRow]
    review_workload: InspectionReviewWorkload
    digest: str


@router.get(
    BASE + "/statistics/inspection-coverage", response_model=InspectionStatistics, responses=ERRORS
)
def inspection_statistics(
    request: Request, project_id: UUID, start: UtcTimestamp, end: UtcTimestamp
):
    query(request, {"start", "end"})
    return service(request).statistics(token(request), project_id, start, end)


class Notice(ResponseModel):
    id: UUID
    resource_kind: Kind
    resource_id: UUID
    event_kind: Literal["assigned", "overdue", "supplement", "decision"]
    occurred_at: UtcTimestamp
    read_at: UtcTimestamp | None


class NoticePage(ResponseModel):
    project_id: UUID
    evaluated_at: UtcTimestamp
    items: list[Notice] = Field(max_length=30)
    next_cursor: UUID | None


class NoticeRead(ResponseModel):
    id: UUID
    read_at: UtcTimestamp


class Acknowledge(ResponseModel):
    pass


def service(request):
    authorization = getattr(request.app.state, "authorization", None)
    if authorization is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    return PersonalWork(authorization)


@router.get(BASE + "/workbench", response_model=WorkPage, responses=ERRORS)
def dashboard(
    request: Request, project_id: UUID, bucket: Bucket = "inspection", after: UUID | None = None
):
    query(request, {"bucket", "after"})
    return service(request).dashboard(token(request), project_id, bucket, after)


@router.get(BASE + "/notices", response_model=NoticePage, responses=ERRORS)
def inbox(request: Request, project_id: UUID, after: UUID | None = None, unread: bool = False):
    query(request, {"after", "unread"})
    return service(request).inbox(token(request), project_id, after=after, unread=unread)


@router.post(BASE + "/notices/{notice_id}/read", response_model=NoticeRead, responses=ERRORS)
@request_body(max_bytes=128)
def mark_read(request: Request, project_id: UUID, notice_id: UUID, body: Acknowledge):
    query(request, set())
    return service(request).mark_read(token(request), project_id, notice_id)


def install_personal(app):
    app.include_router(router, prefix="/api")
    register_request_body(app, "POST", "/api" + BASE + "/notices/{notice_id}/read", mark_read)
