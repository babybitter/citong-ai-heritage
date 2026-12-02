"""T038 HTTP DTOs; authorization and business state remain server responsibilities."""

import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictStr,
    WithJsonSchema,
)

from citong.api.storage_errors import STORAGE_ERROR_CATALOG

MAX_VERSION = 9223372036854775807
MAX_SAFE_INTEGER = 9007199254740991
API_CONTRACT_VERSION = "T038-v1"


def version_string(value: str) -> str:
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value) or int(value) > MAX_VERSION:
        raise ValueError("canonical_version_required")
    return value


def _version_schema():
    bound = str(MAX_VERSION)
    alternatives = []
    for index, digit in enumerate(bound):
        low, high = (1 if index == 0 else 0), int(digit) - 1
        if high >= low:
            char = str(low) if low == high else f"[{low}-{high}]"
            tail = f"[0-9]{{{18 - index}}}" if index < 18 else ""
            alternatives.append(bound[:index] + char + tail)
    return {
        "type": "string",
        "minLength": 1,
        "maxLength": 19,
        "pattern": r"^[1-9][0-9]*(?![\s\S])",
        "anyOf": [
            {"type": "string", "maxLength": 18},
            {"type": "string", "pattern": "^(" + "|".join([*alternatives, bound]) + r")(?![\s\S])"},
        ],
        "description": "Canonical decimal string 1..9223372036854775807; never a JavaScript number.",
        "examples": ["1", "9223372036854775807"],
    }


type VersionString = Annotated[
    str, Field(strict=True), AfterValidator(version_string), WithJsonSchema(_version_schema())
]
LegacyVersionInteger = Annotated[
    int,
    Field(
        strict=True,
        ge=1,
        le=MAX_SAFE_INTEGER,
        description="Deprecated compatibility input for T035 clients; use decimal string.",
        json_schema_extra={"deprecated": True},
    ),
]
ExpectedSecurityVersion = VersionString | LegacyVersionInteger


def utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcTimestamp = Annotated[AwareDatetime, AfterValidator(utc)]


class ResponseModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AccountResponse(ResponseModel):
    id: UUID
    display_name: StrictStr
    actor_subject_id: UUID


class LoginResponse(ResponseModel):
    account: AccountResponse
    csrf_token: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$", min_length=43, max_length=43)]


class SessionResponse(LoginResponse):
    absolute_expires_at: UtcTimestamp


class AccountStatusResponse(ResponseModel):
    id: UUID
    status: Literal["active", "disabled"]
    security_version: VersionString


class ProjectResponse(ResponseModel):
    id: UUID
    name: StrictStr


class ProjectPageResponse(ResponseModel):
    items: list[ProjectResponse] = Field(max_length=100)
    next_cursor: str | None = Field(
        max_length=256, description="Opaque account-bound cursor; null means end."
    )
    evaluated_at: UtcTimestamp


NavigationKey = Literal[
    "home",
    "assets",
    "inspections",
    "issues",
    "followups",
    "reports",
    "reviews",
    "sop",
    "models",
    "knowledge",
    "members",
    "config",
]


class CapabilitiesResponse(ResponseModel):
    project: ProjectResponse
    authorization_version: VersionString
    policy_version: StrictStr
    capability_policy_version: StrictStr
    evaluated_at: UtcTimestamp
    navigation_keys: list[NavigationKey]
    allowed_project_actions: list[Literal["project.read"]]
    resource_action_evaluation: Literal["required"]


class LivenessResponse(ResponseModel):
    status: Literal["ok"]
    service: Literal["citong-api"]
    stage: Literal["foundation"]


class DependencyResponse(ResponseModel):
    status: Literal["ready", "unavailable", "not_configured"]
    # A diagnostic is optional; readiness itself only depends on status.
    code: str | None = Field(default=None, max_length=80)


class DependenciesResponse(ResponseModel):
    database: DependencyResponse
    storage: DependencyResponse
    queue: DependencyResponse


class ReadinessResponse(ResponseModel):
    status: Literal["ready", "not_ready"]
    scope: Literal["infrastructure_only"]
    business_ready: Literal[False]
    dependencies: DependenciesResponse


class PlannedOperationPending(ResponseModel):
    """T037 processing contract only; no task endpoint is registered by T038."""

    operation_id: UUID
    state: Literal["in_progress", "recovering"]
    retry_after_seconds: int = Field(strict=True, ge=1, le=60)


# Stable codes/messages, no raw exception text or caller-supplied interpolation.
ERROR_CATALOG = {
    "AUTH_INVALID_CREDENTIALS": (401, "登录信息无效，请重新输入。", "login"),
    "AUTH_SESSION_INVALID": (401, "会话已失效，请重新登录。", "login"),
    "AUTH_REAUTH_REQUIRED": (401, "此操作需要近期登录，请重新登录后继续。", "login"),
    "AUTH_SERVICE_INVALID": (401, "服务身份无效，请联系管理员检查服务配置。", "operator"),
    "AUTH_FORBIDDEN": (403, "当前账号无权执行此操作，请联系项目管理员。", "permission"),
    "AUTH_CSRF_REJECTED": (403, "会话校验失败，请刷新页面后重试。", "refresh"),
    "AUTH_ORIGIN_REJECTED": (403, "请求来源不符合当前站点配置，请从正式入口访问。", "entry"),
    "ACCOUNT_NOT_FOUND": (404, "目标账号不可用，请刷新列表。", "refresh"),
    "RESOURCE_UNAVAILABLE": (404, "目标资源不可用，请刷新列表或联系项目管理员。", "refresh"),
    "HTTP_NOT_FOUND": (404, "此接口不可用，请检查访问地址。", "entry"),
    "HTTP_METHOD_NOT_ALLOWED": (405, "此接口不支持该请求方法，请更新客户端。", "client"),
    "ACCOUNT_VERSION_CONFLICT": (409, "账号已被更新，请重新读取后确认操作。", "reload_confirm"),
    "ACCOUNT_SELF_DISABLE_REJECTED": (
        409,
        "不能停用当前操作账号，请由其他管理员处理。",
        "operator",
    ),
    "ACCOUNT_LAST_ADMIN_REJECTED": (409, "需要保留可用管理员，请先确认管理交接。", "operator"),
    "RESOURCE_VERSION_CONFLICT": (409, "资源已被更新，请重新读取后确认操作。", "reload_confirm"),
    "RESOURCE_VERSION_REQUIRED": (
        409,
        "此操作需要当前资源版本，请重新读取资源。",
        "reload_confirm",
    ),
    "AUTH_REQUEST_TOO_LARGE": (
        413,
        "请求超过当前接口大小限制，请减少内容后重试。",
        "reduce_request",
    ),
    "AUTH_CONTENT_TYPE_REJECTED": (415, "请求内容类型不受支持，请使用接口规定的格式。", "client"),
    "REQUEST_VALIDATION_FAILED": (422, "请求字段无效，请核对输入后重试。", "correct_input"),
    "AUTH_PASSWORD_POLICY": (422, "密码不符合当前规则，请使用符合要求的新密码。", "correct_input"),
    "AUTH_RATE_LIMITED": (429, "请求过于频繁，请按 Retry-After 提示稍后重试。", "retry_after"),
    "AUTH_INTERNAL_ERROR": (500, "请求未能完成，请保留请求编号并联系管理员。", "operator"),
    "AUTH_UNAVAILABLE": (503, "认证服务暂不可用，请稍后重试。", "retry"),
    "AUTHORIZATION_UNAVAILABLE": (503, "项目授权服务暂不可用，请稍后重试。", "retry"),
    "AUTHORIZATION_CONTEXT_UNAVAILABLE": (
        503,
        "资源授权上下文不可用，请联系项目管理员。",
        "operator",
    ),
    "AUTHORIZATION_POLICY_UNAVAILABLE": (503, "授权政策不可用，请联系项目管理员。", "operator"),
    "AUTHORIZATION_RESOURCE_UNAVAILABLE": (
        503,
        "此资源能力尚未可用，请联系项目管理员。",
        "operator",
    ),
    "AUTHORIZATION_ACTION_UNAVAILABLE": (503, "此操作尚未可用，请联系项目管理员。", "operator"),
    "AUTH_REQUEST_POLICY_UNAVAILABLE": (
        503,
        "此接口的请求策略尚未可用，请联系管理员。",
        "operator",
    ),
}
ERROR_CATALOG.update(STORAGE_ERROR_CATALOG)
ErrorCode = StrEnum("ErrorCode", {code: code for code in ERROR_CATALOG})


class ErrorDetail(ResponseModel):
    code: ErrorCode
    message: StrictStr
    fields: (
        list[
            Literal[
                "login_handle",
                "password",
                "current_password",
                "new_password",
                "expected_security_version",
                "reason",
                "status",
                "account_id",
                "project_id",
                "limit",
                "cursor",
                "request",
            ]
        ]
        | None
    ) = None


class ErrorResponse(ResponseModel):
    error: ErrorDetail
    request_id: UUID


def error_responses(*statuses: int):
    return {
        status: {
            "model": ErrorResponse,
            "description": "Stable error code; no raw input or exception details. See error catalog.",
            "headers": {
                "Cache-Control": {"schema": {"type": "string"}, "description": "no-store"},
                "X-Request-ID": {"schema": {"type": "string", "format": "uuid"}},
                **(
                    {"Retry-After": {"schema": {"type": "integer", "minimum": 1}}}
                    if status == 429
                    else {}
                ),
            },
        }
        for status in statuses
    }
