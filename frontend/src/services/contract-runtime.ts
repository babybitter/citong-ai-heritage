// Generated from packages/contracts/openapi.json. Run pnpm contracts:generate; do not edit.
export const CONTRACT_SHA256 = 'ed72a76ee2d7b494bb57f32308f2bf35fdc31299a0b80bdd1f7325508b754cb3'
export const ERROR_CATALOG = {
  ACCOUNT_LAST_ADMIN_REJECTED: {
    http_status: 409,
    message: '需要保留可用管理员，请先确认管理交接。',
    next_step: 'operator',
  },
  ACCOUNT_NOT_FOUND: {
    http_status: 404,
    message: '目标账号不可用，请刷新列表。',
    next_step: 'refresh',
  },
  ACCOUNT_SELF_DISABLE_REJECTED: {
    http_status: 409,
    message: '不能停用当前操作账号，请由其他管理员处理。',
    next_step: 'operator',
  },
  ACCOUNT_VERSION_CONFLICT: {
    http_status: 409,
    message: '账号已被更新，请重新读取后确认操作。',
    next_step: 'reload_confirm',
  },
  AUTHORIZATION_ACTION_UNAVAILABLE: {
    http_status: 503,
    message: '此操作尚未可用，请联系项目管理员。',
    next_step: 'operator',
  },
  AUTHORIZATION_CONTEXT_UNAVAILABLE: {
    http_status: 503,
    message: '资源授权上下文不可用，请联系项目管理员。',
    next_step: 'operator',
  },
  AUTHORIZATION_POLICY_UNAVAILABLE: {
    http_status: 503,
    message: '授权政策不可用，请联系项目管理员。',
    next_step: 'operator',
  },
  AUTHORIZATION_RESOURCE_UNAVAILABLE: {
    http_status: 503,
    message: '此资源能力尚未可用，请联系项目管理员。',
    next_step: 'operator',
  },
  AUTHORIZATION_UNAVAILABLE: {
    http_status: 503,
    message: '项目授权服务暂不可用，请稍后重试。',
    next_step: 'retry',
  },
  AUTH_CONTENT_TYPE_REJECTED: {
    http_status: 415,
    message: '请求内容类型不受支持，请使用接口规定的格式。',
    next_step: 'client',
  },
  AUTH_CSRF_REJECTED: {
    http_status: 403,
    message: '会话校验失败，请刷新页面后重试。',
    next_step: 'refresh',
  },
  AUTH_FORBIDDEN: {
    http_status: 403,
    message: '当前账号无权执行此操作，请联系项目管理员。',
    next_step: 'permission',
  },
  AUTH_INTERNAL_ERROR: {
    http_status: 500,
    message: '请求未能完成，请保留请求编号并联系管理员。',
    next_step: 'operator',
  },
  AUTH_INVALID_CREDENTIALS: {
    http_status: 401,
    message: '登录信息无效，请重新输入。',
    next_step: 'login',
  },
  AUTH_ORIGIN_REJECTED: {
    http_status: 403,
    message: '请求来源不符合当前站点配置，请从正式入口访问。',
    next_step: 'entry',
  },
  AUTH_PASSWORD_POLICY: {
    http_status: 422,
    message: '密码不符合当前规则，请使用符合要求的新密码。',
    next_step: 'correct_input',
  },
  AUTH_RATE_LIMITED: {
    http_status: 429,
    message: '请求过于频繁，请按 Retry-After 提示稍后重试。',
    next_step: 'retry_after',
  },
  AUTH_REAUTH_REQUIRED: {
    http_status: 401,
    message: '此操作需要近期登录，请重新登录后继续。',
    next_step: 'login',
  },
  AUTH_REQUEST_POLICY_UNAVAILABLE: {
    http_status: 503,
    message: '此接口的请求策略尚未可用，请联系管理员。',
    next_step: 'operator',
  },
  AUTH_REQUEST_TOO_LARGE: {
    http_status: 413,
    message: '请求超过当前接口大小限制，请减少内容后重试。',
    next_step: 'reduce_request',
  },
  AUTH_SERVICE_INVALID: {
    http_status: 401,
    message: '服务身份无效，请联系管理员检查服务配置。',
    next_step: 'operator',
  },
  AUTH_SESSION_INVALID: {
    http_status: 401,
    message: '会话已失效，请重新登录。',
    next_step: 'login',
  },
  AUTH_UNAVAILABLE: {
    http_status: 503,
    message: '认证服务暂不可用，请稍后重试。',
    next_step: 'retry',
  },
  DOWNLOAD_GRANT_EXPIRED: {
    http_status: 410,
    message: '下载票据已到期，请重新获取下载许可。',
    next_step: 'reload_confirm',
  },
  DOWNLOAD_GRANT_INVALID: {
    http_status: 403,
    message: '下载票据无效或不适用于当前证据。',
    next_step: 'reload_confirm',
  },
  DOWNLOAD_GRANT_REVOKED: {
    http_status: 403,
    message: '下载票据已撤销，请重新核对当前权限。',
    next_step: 'reload_confirm',
  },
  DOWNLOAD_RANGE_INVALID: {
    http_status: 416,
    message: '下载范围无效，请使用单一有效字节范围。',
    next_step: 'correct_input',
  },
  HTTP_METHOD_NOT_ALLOWED: {
    http_status: 405,
    message: '此接口不支持该请求方法，请更新客户端。',
    next_step: 'client',
  },
  HTTP_NOT_FOUND: {
    http_status: 404,
    message: '此接口不可用，请检查访问地址。',
    next_step: 'entry',
  },
  IDEMPOTENCY_PAYLOAD_CONFLICT: {
    http_status: 409,
    message: '同一操作标识对应的内容已改变，请保留原意图并重新确认。',
    next_step: 'reload_confirm',
  },
  IDEMPOTENCY_WINDOW_EXPIRED: {
    http_status: 410,
    message: '本次操作的重放窗口已结束，请核查原操作结果。',
    next_step: 'operator',
  },
  REQUEST_VALIDATION_FAILED: {
    http_status: 422,
    message: '请求字段无效，请核对输入后重试。',
    next_step: 'correct_input',
  },
  RESOURCE_UNAVAILABLE: {
    http_status: 404,
    message: '目标资源不可用，请刷新列表或联系项目管理员。',
    next_step: 'refresh',
  },
  RESOURCE_VERSION_CONFLICT: {
    http_status: 409,
    message: '资源已被更新，请重新读取后确认操作。',
    next_step: 'reload_confirm',
  },
  RESOURCE_VERSION_REQUIRED: {
    http_status: 409,
    message: '此操作需要当前资源版本，请重新读取资源。',
    next_step: 'reload_confirm',
  },
  STORAGE_CLEANUP_IN_PROGRESS: {
    http_status: 409,
    message: '已有清理操作正在进行，请查询并恢复原操作。',
    next_step: 'reload_confirm',
  },
  STORAGE_CLEANUP_NOT_DUE: {
    http_status: 409,
    message: '该上传当前不满足暂存清理条件。',
    next_step: 'reload_confirm',
  },
  STORAGE_INTEGRITY_FAILURE: {
    http_status: 503,
    message: '证据字节核验未通过，请联系管理员核查原件。',
    next_step: 'operator',
  },
  STORAGE_RETAINED_OBJECT: {
    http_status: 409,
    message: '该对象已登记或受保留保护，不能按暂存残留清理。',
    next_step: 'operator',
  },
  STORAGE_UNAVAILABLE: {
    http_status: 503,
    message: '证据存储暂不可用，请保留操作编号后重试。',
    next_step: 'retry',
  },
  UPLOAD_ATTEMPT_ACTIVE: {
    http_status: 409,
    message: '当前上传仍在接收，请先取消或等待租约到期。',
    next_step: 'reload_confirm',
  },
  UPLOAD_ATTEMPT_FENCED: {
    http_status: 409,
    message: '上传代次或状态已改变，请读取最新上传状态。',
    next_step: 'reload_confirm',
  },
  UPLOAD_CONTENT_REJECTED: {
    http_status: 422,
    message: '图片内容或声明信息未通过校验，请检查文件后重试。',
    next_step: 'correct_input',
  },
  UPLOAD_EXPIRED: {
    http_status: 410,
    message: '暂存上传已到期，请重新确认采集上下文。',
    next_step: 'reload_confirm',
  },
  UPLOAD_TOO_LARGE: {
    http_status: 413,
    message: '图片超过当前接收限额，请减小文件后重试。',
    next_step: 'reduce_request',
  },
} as const
export const ERROR_FIELDS = [
  'login_handle',
  'password',
  'current_password',
  'new_password',
  'expected_security_version',
  'reason',
  'status',
  'account_id',
  'project_id',
  'limit',
  'cursor',
  'request',
] as const
export const NAVIGATION_KEYS = [
  'home',
  'assets',
  'inspections',
  'issues',
  'followups',
  'reports',
  'reviews',
  'sop',
  'models',
  'knowledge',
  'members',
  'config',
] as const
export const PROJECT_ACTIONS = ['project.read'] as const
