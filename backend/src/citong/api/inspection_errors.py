INSPECTION_ERROR_CATALOG = {
    "INSPECTION_CONFIGURATION_UNAVAILABLE": (
        503,
        "巡检服务配置不可用",
        "联系项目运维核对配置后重试",
    ),
    "INSPECTION_AUTHORITY_UNAVAILABLE": (
        503,
        "巡检专业与取证授权尚未接入",
        "由项目负责人完成权威授权接入",
    ),
    "INSPECTION_AUTHORITY_INVALID": (
        409,
        "巡检授权已变化或不可用",
        "刷新任务并由负责人复核当前授权",
    ),
    "INSPECTION_POINT_UNAVAILABLE": (409, "观察点当前不可执行", "复核点位状态与当前版本"),
    "INSPECTION_ASSIGNEE_INVALID": (
        422,
        "受派人不具备当前执行资格",
        "选择当前项目具备执行权限的人员",
    ),
    "INSPECTION_DEADLINE_EXPIRED": (409, "巡检期限已过", "由项目负责人安排后续巡检计划"),
    "INSPECTION_PLAN_FROZEN": (409, "已启动计划的范围已冻结", "查看原执行或创建后续计划"),
    "INSPECTION_CODE_CONFLICT": (409, "计划编码已存在", "使用当前项目内唯一编码"),
    "INSPECTION_STATE_CONFLICT": (409, "当前状态不允许此操作", "刷新执行状态后重试"),
    "INSPECTION_EVIDENCE_INCOMPLETE": (
        409,
        "必检点证据尚未完整绑定",
        "补齐全部点位的整体、环境与细节证据",
    ),
    "INSPECTION_IDEMPOTENCY_CONFLICT": (
        409,
        "同一请求标识已用于不同操作",
        "原请求重试保持内容一致；新操作使用新标识",
    ),
}
