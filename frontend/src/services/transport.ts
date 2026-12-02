import { ERROR_CATALOG, ERROR_FIELDS } from './contract-runtime.ts'

export type FailureKind = 'http' | 'network' | 'invalid-response' | 'timeout' | 'cancelled'
export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
type ErrorCode = keyof typeof ERROR_CATALOG
type ErrorField = (typeof ERROR_FIELDS)[number]
export class ApiFailure extends Error {
  readonly status: number
  readonly kind: FailureKind
  readonly code?: ErrorCode
  readonly requestId?: string
  readonly fields: readonly ErrorField[]
  readonly retryAfter?: number
  constructor(
    status: number,
    kind: FailureKind = 'http',
    safe: {
      code?: ErrorCode
      requestId?: string
      fields?: ErrorField[]
      retryAfter?: number
    } = {},
  ) {
    super(kind)
    this.status = status
    this.kind = kind
    this.code = safe.code
    this.requestId = safe.requestId
    this.fields = Object.freeze(safe.fields ?? [])
    this.retryAfter = safe.retryAfter
  }
}
export function failureFeedback(error: unknown): {
  message: string
  nextStep: string
  requestId?: string
} {
  if (!(error instanceof ApiFailure))
    return { message: '操作未能完成，请稍后重试。', nextStep: 'retry' }
  if (error.code)
    return {
      message: ERROR_CATALOG[error.code].message,
      nextStep: ERROR_CATALOG[error.code].next_step,
      requestId: error.requestId,
    }
  const local: Partial<Record<number, [string, string]>> = {
    401: ['会话已失效，请重新登录。', 'login'],
    403: ['当前无权执行此操作，请联系项目管理员。', 'permission'],
    404: ['目标不可用，请刷新列表。', 'refresh'],
    409: ['内容已变更，请重新读取并确认；当前输入已保留。', 'reload_confirm'],
    413: ['内容超过当前限制，请减少内容后重试。', 'reduce_request'],
    415: ['文件或请求格式不受支持。', 'correct_input'],
    422: ['请核对输入内容后重试。', 'correct_input'],
    429: ['请求过于频繁，请稍后重试。', 'retry_after'],
    503: ['服务暂不可用，请稍后重试。', 'retry'],
  }
  const kinds: Partial<Record<FailureKind, string>> = {
    cancelled: '已停止本次请求；后台任务的状态未改变。',
    timeout: '请求超时，结果尚未确认，请查询当前状态。',
    network: '网络连接中断，结果尚未确认，请检查连接并查询状态。',
    'invalid-response': '响应格式异常，请保留请求编号并联系管理员。',
  }
  const [message, nextStep] = local[error.status] ?? [
    kinds[error.kind] ?? '请求未能完成，请稍后重试。',
    'retry',
  ]
  return { message, nextStep, requestId: error.requestId }
}
function safeError(status: number, body: unknown, headers: Headers): ApiFailure {
  const item =
    body && typeof body === 'object' && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : {}
  const detail =
    item.error && typeof item.error === 'object' && !Array.isArray(item.error)
      ? (item.error as Record<string, unknown>)
      : {}
  const code =
    typeof detail.code === 'string' &&
    Object.hasOwn(ERROR_CATALOG, detail.code) &&
    ERROR_CATALOG[detail.code as ErrorCode].http_status === status
      ? (detail.code as ErrorCode)
      : undefined
  const headerId = headers.get('X-Request-ID')
  const requestId =
    typeof item.request_id === 'string' &&
    UUID.test(item.request_id) &&
    (!headerId || headerId === item.request_id)
      ? item.request_id
      : undefined
  const fields =
    code &&
    Array.isArray(detail.fields) &&
    detail.fields.length <= 12 &&
    detail.fields.every(
      (field) => typeof field === 'string' && ERROR_FIELDS.includes(field as ErrorField),
    )
      ? (detail.fields as ErrorField[])
      : []
  const retry = headers.get('Retry-After')
  const retryAfter =
    status === 429 && retry && /^[1-9][0-9]{0,4}$/.test(retry) ? Number(retry) : undefined
  return new ApiFailure(status, 'http', { code, requestId, fields, retryAfter })
}
async function jsonBody(
  response: Response,
  maxBytes: number,
  signal: AbortSignal,
): Promise<unknown> {
  if (!/^application\/json(?:\s*;|$)/i.test(response.headers.get('content-type') ?? '')) {
    await response.body?.cancel().catch(() => {})
    throw new ApiFailure(0, 'invalid-response')
  }
  if (!response.body) throw new ApiFailure(0, 'invalid-response')
  const reader = response.body.getReader()
  const chunks: Uint8Array[] = []
  let bytes = 0
  const abort = () => {
    void reader.cancel().catch(() => {})
  }
  signal.addEventListener('abort', abort, { once: true })
  try {
    signal.throwIfAborted()
    while (true) {
      const result = await reader.read()
      signal.throwIfAborted()
      if (result.done) break
      bytes += result.value.byteLength
      if (bytes > maxBytes) {
        await reader.cancel()
        throw new ApiFailure(0, 'invalid-response')
      }
      chunks.push(result.value)
    }
    const data = new Uint8Array(bytes)
    let offset = 0
    for (const chunk of chunks) {
      data.set(chunk, offset)
      offset += chunk.byteLength
    }
    return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(data), (_key, value) => {
      if (typeof value === 'number' && !Number.isFinite(value)) throw new Error('nonfinite')
      return value
    })
  } finally {
    signal.removeEventListener('abort', abort)
    reader.releaseLock()
  }
}

/** Same-origin API paths only. No automatic retry, global session side effect or response logging. */
export function createTransport(
  fetcher: typeof fetch = (...args) => fetch(...args),
  timeoutMs = 10000,
) {
  if (!Number.isFinite(timeoutMs) || timeoutMs < 1 || timeoutMs > 120000)
    throw new Error('Invalid timeout')
  return async function request(path: string, options: RequestInit = {}): Promise<unknown> {
    if (
      !/^\/api\/[A-Za-z0-9/_-]+(?:\?[^#\s\\]*)?$/.test(path) ||
      path.includes('//') ||
      path.includes('/../')
    )
      throw new Error('Invalid API path')
    const timeout = AbortSignal.timeout(timeoutMs)
    const signal = options.signal ? AbortSignal.any([options.signal, timeout]) : timeout
    try {
      signal.throwIfAborted()
      const response = await fetcher(path, {
        ...options,
        signal,
        credentials: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
      })
      signal.throwIfAborted()
      if (response.status === 204) return undefined
      let body: unknown
      try {
        body = await jsonBody(response, response.ok ? 1048576 : 16384, signal)
      } catch {
        signal.throwIfAborted()
        if (response.ok) throw new ApiFailure(0, 'invalid-response')
      }
      if (!response.ok) throw safeError(response.status, body, response.headers)
      return body
    } catch (error) {
      if (options.signal?.aborted) throw new ApiFailure(0, 'cancelled')
      if (timeout.aborted) throw new ApiFailure(0, 'timeout')
      if (error instanceof ApiFailure) throw error
      throw new ApiFailure(0, 'network')
    }
  }
}
