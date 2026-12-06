from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import SkipValidation, ValidationError

from citong.api.assets import key, query
from citong.api.authentication import register_request_body, request_body, request_id, token
from citong.api.contracts import ResponseModel, UtcTimestamp, VersionString, error_responses
from citong.modules.assets.commands import Command, Note
from citong.modules.authorization.models import ResourceRef
from citong.modules.identity.authentication import AuthError
from citong.modules.sop.definition import (
    Compare,
    Edge,
    GraphIssue,
    Step,
    TemplateDefinition,
    parse_for_use,
)
from citong.modules.sop.service import READ, examples

router = APIRouter(tags=["sop-templates"])
BASE = "/projects/{project_id}/sop-templates"
ERRORS = error_responses(401, 403, 404, 409, 413, 415, 422, 500, 503)


class TemplateCreate(Command):
    definition: TemplateDefinition
    reason: Note
    impact_scope: Note


class TemplateSave(TemplateCreate):
    expected_version: VersionString


class TemplateTransition(Command):
    expected_version: VersionString
    reason: Note
    impact_scope: Note


class TemplateEvent(ResponseModel):
    project_id: UUID
    template_id: UUID
    id: UUID
    version: VersionString
    revision: VersionString
    active_revision: VersionString | None
    action: Literal["create", "save", "submit", "approve", "return", "publish", "disable"]
    state: Literal["draft", "in_review", "reviewed", "published", "disabled"]
    account_id: UUID
    actor_id: UUID
    reason: str
    impact_scope: str
    affected_bindings: int
    request_id: UUID
    created_at: UtcTimestamp
    approval_event_id: UUID | None


class TemplateDetail(TemplateEvent):
    definition: TemplateDefinition
    content_digest: str
    allowed_actions: list[Literal["save", "submit", "approve", "return", "publish", "disable"]]


class TemplateSummary(TemplateEvent):
    name: str


class TemplateList(ResponseModel):
    items: list[TemplateSummary]
    next_cursor: str | None
    can_create: bool


class TemplateDiff(ResponseModel):
    from_version: VersionString
    to_version: VersionString
    before_digest: str
    after_digest: str
    changed_steps: list[str]
    changed_fields: list[str]


class ValidationSummary(ResponseModel):
    valid: Literal[True]
    step_count: int


class TemplateIssue(ResponseModel):
    path: str
    message: str


class InvalidTemplate(ResponseModel):
    valid: Literal[False]
    issues: list[TemplateIssue]


_FIELDS = (
    set(TemplateDefinition.model_fields)
    | set(Step.model_fields)
    | set(Edge.model_fields)
    | set(Compare.model_fields)
)
_RULE_MESSAGES = {
    "unknown_value_for_fact": "比较值与所选事实不符。",
    "duplicate_evidence": "同一步骤的证据项目重复。",
    "invalid_terminal_step": "请核对终点结果、恢复入口和多余的出口。",
    "step_needs_exactly_one_final_fallback": "此步骤需要且只能有一个最后执行的默认出口。",
    "expert_review_requires_responsible_expert_and_decision": "复核步骤须由专家负责并要求签认记录。",
    "automated_step_must_be_an_evidence_check": "系统角色只能负责自动检查步骤。",
    "professional_branch_requires_expert_step": "专业决定只能在专家复核步骤分支。",
    "one_fact_per_branch_step": "同一步骤中的条件应使用同一项事实。",
    "shadowed_or_duplicate_branch": "这条规则已被前面的条件完全覆盖。",
    "unreachable_fallback": "前面的条件已耗尽所有值，默认出口无法到达。",
    "duplicate_step": "步骤编号重复。",
    "invalid_start": "入口须指向已定义的步骤。",
    "cycle": "此步骤位于循环中。",
    "unknown_target": "分支目标没有对应的步骤。",
    "invalid_resume": "恢复入口应指向一个可执行步骤。",
    "unreachable_step": "此步骤无法从模板入口到达。",
    "missing_completion_exit": "模板缺少本轮完成出口。",
    "missing_evidence_for_family": "模板缺少此类流程要求的证据。",
    "missing_human_gate": "通往此终点的路径遗漏了巡检人员工作或专家复核。",
    "missing_confirmation_after_latest_field_work": "到达此终点前，最新一轮巡检工作需要专家确认。",
}


def template_issue(location, cause=None, error_type=None):
    path = "definition"
    parts = (*location, *(cause.location if isinstance(cause, GraphIssue) else ()))
    for part in parts:
        if isinstance(part, int):
            path += f"[{part}]"
        elif part in _FIELDS:
            path += "." + part
        else:
            break
    message = _RULE_MESSAGES.get(str(cause), "字段类型、取值或长度不符合模板约束。")
    if error_type == "missing":
        message = "请补全必填字段。"
    elif error_type == "extra_forbidden":
        message = "此处包含模板未定义的字段。"
    return TemplateIssue(path=path, message=message)


def service(request):
    value = getattr(request.app.state, "sop_templates", None)
    if value is None:
        raise AuthError("AUTHORIZATION_RESOURCE_UNAVAILABLE", 503)
    return value


@router.get(BASE, response_model=TemplateList, responses=ERRORS)
def listing(
    request: Request,
    project_id: UUID,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    query(request, {"limit", "cursor"})
    return service(request).listing(token(request), project_id, limit, cursor)


@router.get(BASE + "/examples", response_model=list[TemplateDefinition], responses=ERRORS)
def initial(request: Request, project_id: UUID):
    query(request, set())
    with service(request).auth.resources(
        token(request), project_id, READ, (ResourceRef("sop_collection", project_id),)
    ):
        return examples()


@router.post(
    BASE + "/validate", response_model=ValidationSummary | InvalidTemplate, responses=ERRORS
)
@request_body(max_bytes=524288)
def validate(
    request: Request,
    project_id: UUID,
    body: SkipValidation[TemplateDefinition],
    diagnostics: bool = False,
):
    query(request, {"diagnostics"})
    with service(request).auth.resources(
        token(request), project_id, READ, (ResourceRef("sop_collection", project_id),)
    ):
        try:
            graph = parse_for_use(body)
        except (ValidationError, GraphIssue) as exc:
            if not diagnostics:
                raise AuthError("REQUEST_VALIDATION_FAILED", 422) from exc
            if isinstance(exc, GraphIssue):
                issues = [template_issue((), exc)]
            else:
                issues = [
                    template_issue(error["loc"], error.get("ctx", {}).get("error"), error["type"])
                    for error in exc.errors(include_input=False, include_url=False)[:12]
                ]
            return InvalidTemplate(valid=False, issues=issues)
        return ValidationSummary(valid=True, step_count=len(graph.steps))


def write(request, p, t, op, body):
    query(request, set())
    return service(request).execute(
        token(request), p, t, op, body, key(request), request_id(request)
    )


@router.post(BASE, response_model=TemplateEvent, status_code=201, responses=ERRORS)
@request_body(max_bytes=524288)
def create(request: Request, project_id: UUID, body: TemplateCreate):
    return write(request, project_id, None, "create", body)


@router.get(BASE + "/{template_id}", response_model=TemplateDetail, responses=ERRORS)
def detail(request: Request, project_id: UUID, template_id: UUID):
    query(request, set())
    return service(request).read(token(request), project_id, template_id)


@router.get(
    BASE + "/{template_id}/versions/{version}", response_model=TemplateDetail, responses=ERRORS
)
def version(request: Request, project_id: UUID, template_id: UUID, version: VersionString):
    query(request, set())
    return service(request).read(token(request), project_id, template_id, int(version))


@router.get(
    BASE + "/{template_id}/differences/{left}/{right}",
    response_model=TemplateDiff,
    responses=ERRORS,
)
def differences(
    request: Request, project_id: UUID, template_id: UUID, left: VersionString, right: VersionString
):
    query(request, set())
    return service(request).differences(
        token(request), project_id, template_id, int(left), int(right)
    )


@router.post(BASE + "/{template_id}/revisions", response_model=TemplateEvent, responses=ERRORS)
@request_body(max_bytes=524288)
def save(request: Request, project_id: UUID, template_id: UUID, body: TemplateSave):
    return write(request, project_id, template_id, "save", body)


def transition(op):
    @request_body(max_bytes=16384)
    def handle(request: Request, project_id: UUID, template_id: UUID, body: TemplateTransition):
        return write(request, project_id, template_id, op, body)

    handle.__name__ = "sop_template_" + op
    return handle


commands = [
    (BASE, create),
    (BASE + "/validate", validate),
    (BASE + "/{template_id}/revisions", save),
]
for action in ("submit", "approve", "return", "publish", "disable"):
    operation = transition(action)
    path = BASE + "/{template_id}/" + action
    router.add_api_route(
        path,
        operation,
        methods=["POST"],
        response_model=TemplateEvent,
        responses=ERRORS,
        openapi_extra={"x-body-budget-bytes": 16384},
    )
    commands.append((path, operation))


def install_sop_templates(app):
    app.include_router(router, prefix="/api")
    for path, func in commands:
        register_request_body(app, "POST", "/api" + path, func)
