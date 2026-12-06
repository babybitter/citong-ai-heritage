import { timestamp, versionString } from './api.ts'
import { choice, id, invalid, postHeaders, record, text } from './inspection-boundary.ts'
import { createTransport } from './transport.ts'
import { parseStatistics } from './inspection-statistics.ts'

function digest(value: unknown) {
  return typeof value === 'string' && /^[a-f0-9]{64}$/.test(value) ? value : invalid()
}
export function metrics(value: unknown) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return invalid()
  const r = value as Record<string, unknown>
  if (r.query_version === 'T093-inspection-reviews-v2') {
    const project = id(r.project_id),
      frozen = parseStatistics(r, project)
    return { ...frozen, project, at: frozen.asOf }
  }
  const count = (n: unknown) =>
    typeof n === 'number' && Number.isSafeInteger(n) && n >= 0 ? n : invalid()
  if (!Array.isArray(r.rows)) return invalid()
  const rows = r.rows.map((raw) => {
    if (!raw || typeof raw !== 'object') return invalid()
    const v = raw as Record<string, unknown>
    if (typeof v.included !== 'boolean') return invalid()
    return {
      execution: v.execution_id == null ? null : id(v.execution_id),
      point: id(v.point_id),
      included: v.included,
      reason: v.reason == null ? '' : text(v.reason, 2000),
    }
  })
  const denominator = count(r.denominator),
    numerator = r.numerator === null ? null : count(r.numerator)
  if (Object.hasOwn(r, 'review_workload')) return invalid()
  if (
    denominator !== rows.filter((row) => row.included).length ||
    (numerator !== null && numerator > denominator)
  )
    return invalid()
  return {
    project: id(r.project_id),
    start: timestamp(r.window_start),
    end: timestamp(r.window_end),
    at: timestamp(r.as_of),
    digest: digest(r.digest),
    denominator,
    numerator,
    rows,
    reviews: null,
  }
}
const baseFields = [
  'batch_id',
  'template',
  'window_start',
  'window_end',
  'created_at',
  'metrics_digest',
]
function summary(v: Record<string, unknown>) {
  return {
    id: id(v.batch_id),
    template: choice(v.template, ['daily', 'periodic'] as const),
    start: timestamp(v.window_start),
    end: timestamp(v.window_end),
    created: timestamp(v.created_at),
    digest: digest(v.metrics_digest),
  }
}
export function parseBatch(raw: unknown, project: string, batchId?: string) {
  const r = record(raw, [...baseFields, 'items', 'statistics']),
    head = summary(r),
    stats = metrics(r.statistics)
  if (
    !Array.isArray(r.items) ||
    !r.items.length ||
    r.items.length > 30 ||
    stats.project !== project ||
    Date.parse(stats.start) !== Date.parse(head.start) ||
    Date.parse(stats.end) !== Date.parse(head.end) ||
    stats.digest !== head.digest ||
    (batchId && head.id !== batchId)
  )
    return invalid()
  const items = r.items.map((raw, idx) => {
    const item = record(raw, [
      'ordinal',
      'review_id',
      'review_version',
      'state',
      'error_code',
      'report_id',
      'report_version',
    ])
    const state = choice(item.state, ['pending', 'failed', 'succeeded'] as const)
    if (
      item.ordinal !== idx + 1 ||
      (state === 'succeeded') !== (item.report_id !== null && item.report_version !== null) ||
      (state === 'failed') !== (item.error_code !== null)
    )
      return invalid()
    return {
      ordinal: idx + 1,
      state,
      review: id(item.review_id),
      reviewVersion: versionString(item.review_version),
      error: item.error_code === null ? null : text(item.error_code),
      report: item.report_id === null ? null : id(item.report_id),
      version: item.report_version === null ? null : versionString(item.report_version),
    }
  })
  return { ...head, stats, items }
}
export type BatchResult = ReturnType<typeof parseBatch>
export type BatchSummary = ReturnType<typeof summary>
const request = createTransport(undefined, 120000)
const base = (project: string) => `/api/projects/${id(project)}/report-batches`
export const batchApi = {
  async list(project: string, cursor: string | null, signal: AbortSignal) {
    const query = new URLSearchParams({ limit: '30' })
    if (cursor) query.set('cursor', cursor)
    const r = record(await request(base(project) + '?' + query, { signal }), [
      'items',
      'next_cursor',
    ])
    if (!Array.isArray(r.items) || r.items.length > 30) return invalid()
    return {
      items: r.items.map((raw) => summary(record(raw, baseFields))),
      next: r.next_cursor === null ? null : text(r.next_cursor, 256),
    }
  },
  async read(project: string, batch: string, signal: AbortSignal) {
    return parseBatch(await request(base(project) + '/' + id(batch), { signal }), project, batch)
  },
  async create(project: string, body: object, key: string, csrf: string, signal: AbortSignal) {
    return parseBatch(
      await request(base(project), {
        method: 'POST',
        headers: postHeaders(csrf, key),
        body: JSON.stringify(body),
        signal,
      }),
      project,
    )
  },
  async retry(
    project: string,
    batch: string,
    ordinals: number[],
    csrf: string,
    signal: AbortSignal,
  ) {
    return parseBatch(
      await request(base(project) + '/' + id(batch) + '/retry', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({ ordinals }),
        signal,
      }),
      project,
      batch,
    )
  },
}
