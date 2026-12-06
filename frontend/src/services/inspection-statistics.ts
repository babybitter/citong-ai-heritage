import { timestamp, versionString } from './api.ts'
import { choice, id, invalid, record, text } from './inspection-boundary.ts'
import { createTransport } from './transport.ts'

export const reasons: Record<string, string> = {
  demonstration_point: '演示点位',
  cancelled_after_freeze: '冻结后取消',
  not_submitted: '尚未提交',
  supplement_requested: '已要求补证',
  evidence_ineligible: '证据不满足统计条件',
  conflicting_coverage: '覆盖意见有分歧',
  limited_coverage: '已核对为受限覆盖',
  confirmed_coverage: '已核对要求范围及证据',
  coverage_not_assessed: '尚无覆盖核对',
}
const count = (v: unknown) =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 ? v : invalid()
const flag = (v: unknown) => (typeof v === 'boolean' ? v : invalid())
const request = createTransport()

export const reviewStates = {
  assigned: '待受理',
  in_review: '复核中',
  confirmed: '确认',
  corrected: '已纠正',
  false_positive: '误报',
  needs_evidence: '待补证',
  disputed: '有争议',
} as const

export function reviewWorkload(
  raw: unknown,
  points: { execution: string | null; included: boolean }[],
) {
  const value = record(raw, ['pending', 'rows'])
  if (!Array.isArray(value.rows)) return invalid()
  const included = new Set(points.filter((p) => p.included).map((p) => p.execution))
  for (const p of points) if (!p.included) included.delete(p.execution)
  const seen = new Set<string>()
  const rows = value.rows.map((v) => {
    const r = record(v, ['review_id', 'execution_id', 'review_version', 'state'])
    const review = id(r.review_id),
      execution = id(r.execution_id)
    if (seen.has(review) || !included.has(execution)) return invalid()
    seen.add(review)
    const state = choice(r.state, Object.keys(reviewStates) as (keyof typeof reviewStates)[])
    return {
      review,
      execution,
      version: versionString(r.review_version),
      state,
      pending: state === 'assigned' || state === 'in_review',
    }
  })
  const pending = count(value.pending)
  if (rows.filter((r) => r.pending).length !== pending) return invalid()
  return { rows, pending }
}

export function parseStatistics(raw: unknown, project: string) {
  const hasReviews = raw !== null && typeof raw === 'object' && 'review_workload' in raw
  const x = record(raw, [
    'project_id',
    'window_start',
    'window_end',
    'as_of',
    'query_version',
    'numerator',
    'denominator',
    'submitted',
    'confirmed',
    'unassessed',
    'excluded',
    'rows',
    'digest',
    ...(hasReviews ? ['review_workload'] : []),
  ])
  if (
    id(x.project_id) !== project ||
    !Array.isArray(x.rows) ||
    typeof x.digest !== 'string' ||
    !/^[0-9a-f]{64}$/.test(x.digest)
  )
    return invalid()
  const exclusions = record(x.excluded, ['demonstration_project', 'demonstration_points'])
  const rows = x.rows.map((raw) => {
    const r = record(raw, [
      'plan_id',
      'plan_version',
      'plan_name',
      'execution_id',
      'point_id',
      'point_version',
      'point_name',
      'due_at',
      'execution_state',
      'included',
      'submitted',
      ...(hasReviews ? ['overdue_unsubmitted'] : []),
      'coverage',
      'reason',
    ])
    return {
      plan: id(r.plan_id),
      planVersion: versionString(r.plan_version),
      planName: text(r.plan_name, 200),
      execution: id(r.execution_id),
      point: id(r.point_id),
      pointVersion: versionString(r.point_version),
      pointName: text(r.point_name, 200),
      due: timestamp(r.due_at),
      state: text(r.execution_state),
      included: flag(r.included),
      submitted: flag(r.submitted),
      overdueUnsubmitted: hasReviews ? flag(r.overdue_unsubmitted) : null,
      covered: r.coverage === null ? null : flag(r.coverage),
      reason: text(r.reason),
    }
  })
  const included = rows.filter((r) => r.included),
    confirmed = count(x.confirmed),
    unassessed = count(x.unassessed),
    submitted = count(x.submitted)
  const numerator = x.numerator === null ? null : count(x.numerator)
  const keys = new Set(rows.map((row) => [row.plan, row.planVersion, row.point].join('/')))
  if (hasReviews !== (x.query_version === 'T093-inspection-reviews-v2')) return invalid()
  if (
    rows.some(
      (r) => r.overdueUnsubmitted && (!r.included || r.submitted || r.state === 'cancelled'),
    )
  )
    return invalid()
  if (keys.size !== rows.length || (exclusions.demonstration_project === true && rows.length > 0))
    return invalid()
  if (
    included.length !== count(x.denominator) ||
    count(exclusions.demonstration_points) !== rows.length - included.length ||
    included.filter((r) => r.covered === true).length !== confirmed ||
    included.filter((r) => r.covered === null).length !== unassessed ||
    included.filter((r) => r.submitted).length !== submitted ||
    numerator !== (included.length && !unassessed ? confirmed : null)
  )
    return invalid()
  return {
    rows,
    denominator: included.length,
    numerator,
    confirmed,
    submitted,
    unassessed,
    start: timestamp(x.window_start),
    end: timestamp(x.window_end),
    asOf: timestamp(x.as_of),
    queryVersion: text(x.query_version),
    projectExcluded: flag(exclusions.demonstration_project),
    excluded: rows.length - included.length,
    digest: x.digest,
    reviews: hasReviews ? reviewWorkload(x.review_workload, rows) : null,
  }
}

export async function readInspectionStatistics(
  project: string,
  start: string,
  end: string,
  signal: AbortSignal,
) {
  const q = new URLSearchParams({ start: start + 'T00:00:00+08:00', end: end + 'T00:00:00+08:00' })
  const stats = parseStatistics(
    await request(`/api/projects/${id(project)}/statistics/inspection-coverage?${q}`, { signal }),
    project,
  )
  if (
    Date.parse(stats.start) !== Date.parse(start + 'T00:00:00+08:00') ||
    Date.parse(stats.end) !== Date.parse(end + 'T00:00:00+08:00')
  )
    return invalid()
  return stats
}
