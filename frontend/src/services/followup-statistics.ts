import { timestamp, versionString } from './api.ts'
import { id, invalid, record, text, choice } from './inspection-boundary.ts'
import { createTransport } from './transport.ts'

export const states = {
  unclaimed: '待执行',
  in_progress: '执行中',
  feedback_submitted: '反馈已提交',
  awaiting_acceptance: '待专家验收',
  professionally_checked: '已专业验收',
  closed: '已关闭',
  cancelled: '已取消',
} as const
const flag = (v: unknown) => (typeof v === 'boolean' ? v : invalid())

export function parseFollowupStatistics(
  value: unknown,
  project: string,
  start: string,
  end: string,
) {
  const data = record(value, [
    'project_id',
    'window_start',
    'window_end',
    'as_of',
    'excluded_demonstration_project',
    'denominator',
    'closed',
    'overdue',
    'paired',
    'rows',
  ])
  if (
    id(data.project_id) !== project ||
    Date.parse(timestamp(data.window_start)) !== Date.parse(start) ||
    Date.parse(timestamp(data.window_end)) !== Date.parse(end) ||
    !Array.isArray(data.rows)
  )
    return invalid()
  const demo = flag(data.excluded_demonstration_project)
  const seen = new Set<string>()
  const rows = data.rows.map((value) => {
    const item = record(value, [
      'followup_id',
      'version',
      'point_name',
      'purpose',
      'state',
      'original_due',
      'current_due',
      'overdue',
      'reopened_round',
      'visible_successor',
      'has_baseline',
      'has_feedback',
    ])
    const task = id(item.followup_id)
    const original = timestamp(item.original_due)
    if (Date.parse(original) < Date.parse(start) || Date.parse(original) >= Date.parse(end))
      return invalid()
    if (seen.has(task)) return invalid()
    seen.add(task)
    const state = choice(item.state, Object.keys(states) as (keyof typeof states)[])
    const baseline = flag(item.has_baseline),
      feedback = flag(item.has_feedback)
    const successor = flag(item.visible_successor),
      overdue = flag(item.overdue)
    if ((state === 'closed' || state === 'cancelled') && overdue) return invalid()
    return {
      task,
      version: versionString(item.version),
      point: text(item.point_name),
      state,
      purpose: choice(item.purpose, ['recapture', 'remeasure'] as const),
      original,
      current: timestamp(item.current_due),
      overdue,
      reopened: flag(item.reopened_round),
      successor,
      closed: state === 'closed' && !successor,
      paired: baseline && feedback,
      baseline,
      feedback,
    }
  })
  const closed = rows.filter((r) => r.closed).length,
    overdue = rows.filter((r) => r.overdue).length,
    paired = rows.filter((r) => r.paired).length
  if (
    (demo && rows.length) ||
    data.denominator !== rows.length ||
    data.closed !== closed ||
    data.overdue !== overdue ||
    data.paired !== paired
  )
    return invalid()
  return { rows, closed, overdue, paired, asOf: timestamp(data.as_of) }
}

const request = createTransport()
export async function readFollowupStatistics(
  project: string,
  start: string,
  end: string,
  signal: AbortSignal,
) {
  const q = new URLSearchParams({ start, end })
  return parseFollowupStatistics(
    await request(`/api/projects/${id(project)}/statistics/followups?${q}`, { signal }),
    project,
    start,
    end,
  )
}
