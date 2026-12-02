"""T040 entries merged into the one T038 closed error catalogue before enum construction."""

STORAGE_ERROR_CATALOG = {
    "STORAGE_UNAVAILABLE": (503, "证据存储暂不可用，请保留操作编号后重试。", "retry"),
    "STORAGE_INTEGRITY_FAILURE": (503, "证据字节核验未通过，请联系管理员核查原件。", "operator"),
    "UPLOAD_CONTENT_REJECTED": (
        422,
        "图片内容或声明信息未通过校验，请检查文件后重试。",
        "correct_input",
    ),
    "UPLOAD_TOO_LARGE": (413, "图片超过当前接收限额，请减小文件后重试。", "reduce_request"),
    "UPLOAD_EXPIRED": (410, "暂存上传已到期，请重新确认采集上下文。", "reload_confirm"),
    "UPLOAD_ATTEMPT_FENCED": (409, "上传代次或状态已改变，请读取最新上传状态。", "reload_confirm"),
    "UPLOAD_ATTEMPT_ACTIVE": (409, "当前上传仍在接收，请先取消或等待租约到期。", "reload_confirm"),
    "IDEMPOTENCY_WINDOW_EXPIRED": (410, "本次操作的重放窗口已结束，请核查原操作结果。", "operator"),
    "IDEMPOTENCY_PAYLOAD_CONFLICT": (
        409,
        "同一操作标识对应的内容已改变，请保留原意图并重新确认。",
        "reload_confirm",
    ),
    "STORAGE_RETAINED_OBJECT": (409, "该对象已登记或受保留保护，不能按暂存残留清理。", "operator"),
    "STORAGE_CLEANUP_NOT_DUE": (409, "该上传当前不满足暂存清理条件。", "reload_confirm"),
    "STORAGE_CLEANUP_IN_PROGRESS": (
        409,
        "已有清理操作正在进行，请查询并恢复原操作。",
        "reload_confirm",
    ),
    "DOWNLOAD_GRANT_INVALID": (403, "下载票据无效或不适用于当前证据。", "reload_confirm"),
    "DOWNLOAD_GRANT_EXPIRED": (410, "下载票据已到期，请重新获取下载许可。", "reload_confirm"),
    "DOWNLOAD_GRANT_REVOKED": (403, "下载票据已撤销，请重新核对当前权限。", "reload_confirm"),
    "DOWNLOAD_RANGE_INVALID": (416, "下载范围无效，请使用单一有效字节范围。", "correct_input"),
}


def public_storage_code(code):
    if code in STORAGE_ERROR_CATALOG:
        return code
    if code in {
        "STORAGE_OBJECT_MISSING",
        "STORAGE_OBJECT_BINDING_MISMATCH",
        "STORAGE_INPUT_MISMATCH",
    }:
        return "STORAGE_INTEGRITY_FAILURE"
    if code in {
        "UPLOAD_SIZE_EXCEEDED",
        "IMAGE_PIXEL_BUDGET_EXCEEDED",
        "IMAGE_METADATA_BUDGET_EXCEEDED",
        "IMAGE_WORKING_BUDGET_EXCEEDED",
        "IMAGE_OUTPUT_BUDGET_EXCEEDED",
    }:
        return "UPLOAD_TOO_LARGE"
    if code in {
        "UPLOAD_EXPECTATION_INVALID",
        "UPLOAD_COMMAND_INVALID",
        "UPLOAD_CHUNK_INVALID",
        "UPLOAD_SIZE_MISMATCH",
        "UPLOAD_HASH_MISMATCH",
        "IMAGE_DECODE_INVALID",
        "IMAGE_MEDIA_TYPE_MISMATCH",
        "IMAGE_MULTIFRAME_REJECTED",
        "IMAGE_ORIENTATION_INVALID",
    }:
        return "UPLOAD_CONTENT_REJECTED"
    if code in {"DOWNLOAD_GRANT_SCOPE_MISMATCH", "DOWNLOAD_GRANT_CONTEXT_INVALID"}:
        return "DOWNLOAD_GRANT_INVALID"
    return "STORAGE_UNAVAILABLE"
