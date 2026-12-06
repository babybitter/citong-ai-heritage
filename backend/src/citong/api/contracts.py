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
    operation_id: UUID
    state: Literal["in_progress", "recovering"]
    retry_after_seconds: int = Field(strict=True, ge=1, le=60)


ERROR_CATALOG = {
    "OBSERVATION_EVIDENCE_UNAVAILABLE": (409, "影像未满足当前观测关联条件", "refresh"),
    "OBSERVATION_EVIDENCE_INTEGRITY": (409, "影像实物完整性校验未通过", "operator"),
    "OBSERVATION_STORAGE_UNAVAILABLE": (503, "影像实物校验服务尚未接入", "operator"),
    "OBSERVATION_IDEMPOTENCY_CONFLICT": (409, "同一请求标识已用于不同观测操作", "refresh"),
    "OBSERVATION_CODE_CONFLICT": (409, "观测编码已存在", "correct_input"),
    "OBSERVATION_RETURN_UNAVAILABLE": (503, "权威专家退回来源尚未接入", "operator"),
    "OBSERVATION_RETURN_INVALID": (409, "当前专家退回记录无效或已变化", "refresh"),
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
from citong.api.asset_errors import ASSET_ERROR_CATALOG

ERROR_CATALOG.update(STORAGE_ERROR_CATALOG)
from citong.api.inspection_errors import INSPECTION_ERROR_CATALOG

ERROR_CATALOG.update(ASSET_ERROR_CATALOG)
ERROR_CATALOG.update(INSPECTION_ERROR_CATALOG)
ERROR_CATALOG.update(
    {
        "CONDITION_AUTHORITY_UNAVAILABLE": (503, "当前专业决定来源尚未接入", "operator"),
        "CONDITION_AUTHORITY_INVALID": (409, "当前专业决定或精确依据已变化", "refresh"),
        "CONDITION_EVIDENCE_UNAVAILABLE": (409, "精确历史证据或当前使用许可不可用", "refresh"),
        "CONDITION_SCOPE_CONFLICT": (409, "构件范围或当前对象状态已变化", "refresh"),
        "CONDITION_SCOPE_LIMIT": (422, "本次关系变更超出可核验范围", "correct_input"),
        "CONDITION_STATE_CONFLICT": (409, "关系状态或版本发生冲突", "refresh"),
        "CONDITION_IDEMPOTENCY_CONFLICT": (409, "请求标识已用于不同关系命令", "refresh"),
        "CONDITION_CONFIGURATION_UNAVAILABLE": (503, "关系命令配置不可用", "operator"),
    }
)
ERROR_CATALOG.update(
    {
        "REVIEW_UNAVAILABLE": (503, "专业复核存储尚未接入", "operator"),
        "REVIEW_SOURCE_CHANGED": (409, "精确复核依据已变化", "refresh"),
        "REVIEW_ASSIGNMENT_CHANGED": (409, "当前专家任命或分派已变化", "refresh"),
        "REVIEW_STATE_CONFLICT": (409, "复核状态或版本发生冲突", "refresh"),
        "REVIEW_IDEMPOTENCY_CONFLICT": (409, "请求标识已用于不同复核命令", "refresh"),
        "REVIEW_SCOPE_LIMIT": (422, "复核范围超出可核验上限", "correct_input"),
    }
)
ERROR_CATALOG.update(
    {
        "FOLLOWUP_STATE_CONFLICT": (409, "复查任务状态或当前分派已变化", "refresh"),
        "FOLLOWUP_EVIDENCE_MISSING": (409, "复查证据与要求不符或缺少指定视角", "refresh"),
        "FOLLOWUP_ACCEPTANCE_INVALID": (409, "缺少独立且有效的专业验收", "refresh"),
        "FOLLOWUP_IDEMPOTENCY_CONFLICT": (409, "请求标识已用于不同的复查操作", "refresh"),
        "FOLLOWUP_UNAVAILABLE": (503, "复查任务存储或密钥尚未就绪", "operator"),
    }
)
ERROR_CATALOG.update(
    {
        "KNOWLEDGE_UNAVAILABLE": (503, "知识版本库尚未接入", "operator"),
        "KNOWLEDGE_STATE_CONFLICT": (409, "当前版本仍待核验或已改变状态", "refresh"),
        "KNOWLEDGE_COMMAND_CONFLICT": (409, "来源版本或请求标识已用于不同知识内容", "refresh"),
    }
)
ERROR_CATALOG.update(
    {
        "REPORT_IDEMPOTENCY_CONFLICT": (409, "请求标识已用于不同报告命令", "refresh"),
        "REPORT_STATISTICS_UNAVAILABLE": (409, "统计明细缺少可核对的项目来源", "refresh"),
        "REPORT_BATCH_OUTSIDE_WINDOW": (409, "此复核来源不属于该批次冻结的时间窗口", "refresh"),
        "REPORT_SNAPSHOT_INVALID": (409, "报告快照的完整性核对失败", "operator"),
        "REPORT_STATE_CONFLICT": (409, "报告当前状态不支持此操作", "refresh"),
        "REPORT_SOURCE_CHANGED": (409, "报告依据已更新，请核对后创建新版本", "refresh"),
        "REPORT_CONTENT_INCOMPLETE": (409, "报告缺少必需的专业决定或正文", "refresh"),
        "REPORT_EVIDENCE_UNAVAILABLE": (409, "报告证据不完整或已超出可用范围", "refresh"),
        "REPORT_IMAGE_EXPORT_LIMIT": (
            413,
            "报告影像超过单次导出上限，可导出证据索引",
            "reduce_request",
        ),
    }
)
ERROR_CATALOG.update(
    {
        "JOB_UNAVAILABLE": (503, "后台任务存储或队列服务尚未就绪", "operator"),
        "JOB_IDEMPOTENCY_CONFLICT": (409, "请求标识已用于不同的后台任务指令", "refresh"),
        "JOB_STATE_CONFLICT": (409, "当前后台任务状态不允许此操作", "refresh"),
        "JOB_FENCING_CONFLICT": (409, "任务执行租约已过期或已被取消", "refresh"),
        "SOP_INSTANCE_UNAVAILABLE": (503, "SOP实例执行服务尚未就绪", "operator"),
        "SOP_INSTANCE_IDEMPOTENCY_CONFLICT": (
            409,
            "请求标识或事件键已用于不同的SOP操作",
            "refresh",
        ),
        "SOP_INSTANCE_STATE_CONFLICT": (409, "当前SOP实例状态或步骤不允许此操作", "refresh"),
        "SOP_INSTANCE_EVIDENCE_MISSING": (409, "当前步骤缺少必需证据，请补齐后推进", "refresh"),
        "SOP_STEP_ALREADY_ADVANCED": (409, "SOP步骤已推进，请刷新最新实例状态", "refresh"),
        "SOP_HUMAN_TOKEN_CONFLICT": (
            409,
            "人工节点版本令牌已更新或已被处置，请刷新待办与历史意见后重试",
            "refresh",
        ),
        "VIDEO_EXTENSION_DISABLED": (
            503,
            "可选视频抽帧扩展已关闭，请继续使用图片采集流程",
            "operator",
        ),
        "VIDEO_EXTENSION_UNAVAILABLE": (
            503,
            "可选视频抽帧扩展或数据表尚未就绪",
            "operator",
        ),
        "VIDEO_TOOLCHAIN_UNAVAILABLE": (
            503,
            "服务器未就绪视频解码工具，暂不可抽取帧",
            "operator",
        ),
        "VIDEO_SIZE_EXCEEDED": (
            413,
            "视频文件大小超出允许限制，请控制在允许范围内",
            "correct_input",
        ),
        "VIDEO_DIGEST_MISMATCH": (
            422,
            "实际上传视频摘要或字节长度与登记不一致",
            "correct_input",
        ),
        "VIDEO_CORRUPT_OR_UNSUPPORTED": (
            422,
            "视频文件损坏或编码格式不受支持，仅支持 MP4/MOV",
            "correct_input",
        ),
        "VIDEO_DURATION_EXCEEDED": (
            422,
            "视频时长超出允许上限，请裁剪后重试",
            "correct_input",
        ),
        "VIDEO_FRAME_BUDGET_EXCEEDED": (
            422,
            "按当前抽帧间隔将超出单视频最大帧数上限",
            "correct_input",
        ),
        "VIDEO_INTERVAL_INVALID": (422, "抽帧时间间隔参数无效", "correct_input"),
        "VIDEO_IDEMPOTENCY_CONFLICT": (409, "请求标识已用于不同的视频命令", "refresh"),
        "VIDEO_STATE_CONFLICT": (409, "当前视频状态不允许执行此操作", "refresh"),
        "VIDEO_SOURCE_MISSING": (409, "视频源文件尚未上传或已失效，请重新上传", "refresh"),
        "VIDEO_POINT_MISMATCH": (409, "所选帧与目标观察点不一致，请核对后重试", "refresh"),
        "VIDEO_FRAME_ALREADY_SELECTED": (
            409,
            "部分候选帧已转为正式选择或已作废，请刷新帧列表",
            "refresh",
        ),
    }
)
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
                "code",
                "kind",
                "name",
                "asset_id",
                "parent_id",
                "parent_version",
                "place_id",
                "expected_version",
                "location_description",
                "recapture_requirements",
                "source_reference",
                "rows",
                "row_number",
                "data",
                "version",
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
