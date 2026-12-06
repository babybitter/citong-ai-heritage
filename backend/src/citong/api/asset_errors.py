ASSET_ERROR_CATALOG = {
    "ASSET_CODE_CONFLICT": (409, "该编码已存在且不能重复使用，请更换编码。", "correct_input"),
    "ASSET_PARENT_INVALID": (422, "父对象与当前层级不匹配，请选择允许的父对象。", "correct_input"),
    "ASSET_ANCESTOR_INACTIVE": (409, "当前父对象或祖先已停用，请重新核对层级。", "reload_confirm"),
    "ASSET_ACTIVATION_UNAVAILABLE": (
        503,
        "启用所需的专业及用途确认尚未可用，可先保存草稿。",
        "operator",
    ),
    "ASSET_CONFIRMATION_INVALID": (
        409,
        "启用确认已失效或不适用当前版本，请重新核对。",
        "reload_confirm",
    ),
    "ASSET_COMMAND_CONFIGURATION_UNAVAILABLE": (
        503,
        "档案操作的幂等配置不一致，请联系管理员。",
        "operator",
    ),
    "ASSET_IDEMPOTENCY_CONFLICT": (
        409,
        "此操作编号已用于其他内容，请核对后使用新操作。",
        "reload_confirm",
    ),
}
