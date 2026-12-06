import { timestamp } from './api.ts'
import { choice, id, invalid, record, text } from './inspection-boundary.ts'
import { createTransport } from './transport.ts'
const request = createTransport()
const kinds = ['inspection', 'expert_review', 'followup'] as const
export const buckets = [...kinds, 'overdue'] as const
export type WorkBucket = (typeof buckets)[number]
const date = (v: unknown) => (v === null ? null : timestamp(v))
const count = (v: unknown) =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 ? v : invalid()
function page(data: unknown, project: string, extra: string[]) {
  const p = record(data, ['project_id', 'items', 'next_cursor', 'evaluated_at', ...extra])
  if (id(p.project_id) !== project || !Array.isArray(p.items) || p.items.length > 30)
    return invalid()
  return {
    raw: p,
    rows: p.items as unknown[],
    next: p.next_cursor === null ? null : id(p.next_cursor),
    at: timestamp(p.evaluated_at),
  }
}
export async function readWork(
  project: string,
  bucket: WorkBucket,
  after: string | null,
  signal: AbortSignal,
) {
  const q = new URLSearchParams({ bucket })
  if (after) q.set('after', id(after))
  const p = page(
    await request(`/api/projects/${id(project)}/workbench?${q}`, { signal }),
    project,
    ['totals', 'excluded_demonstration'],
  )
  const t = record(p.raw.totals, buckets)
  if (typeof p.raw.excluded_demonstration !== 'boolean') return invalid()
  return {
    at: p.at,
    next: p.next,
    excluded: p.raw.excluded_demonstration,
    totals: {
      inspection: count(t.inspection),
      expert_review: count(t.expert_review),
      followup: count(t.followup),
      overdue: count(t.overdue),
    },
    items: p.rows.map((raw) => {
      const r = record(raw, ['resource_kind', 'resource_id', 'state', 'title', 'due_at'])
      return {
        kind: choice(r.resource_kind, kinds),
        id: id(r.resource_id),
        state: text(r.state),
        title: text(r.title, 4000),
        due: date(r.due_at),
      }
    }),
  }
}
export async function readNotices(
  project: string,
  unread: boolean,
  after: string | null,
  signal: AbortSignal,
) {
  const q = new URLSearchParams({ unread: String(unread) })
  if (after) q.set('after', id(after))
  const p = page(
    await request(`/api/projects/${id(project)}/notices?${q}`, { signal }),
    project,
    [],
  )
  return {
    next: p.next,
    items: p.rows.map((raw) => {
      const r = record(raw, [
        'id',
        'resource_kind',
        'resource_id',
        'event_kind',
        'occurred_at',
        'read_at',
      ])
      return {
        id: id(r.id),
        kind: choice(r.resource_kind, kinds),
        target: id(r.resource_id),
        event: choice(r.event_kind, ['assigned', 'supplement', 'decision', 'overdue'] as const),
        at: timestamp(r.occurred_at),
        read: date(r.read_at),
      }
    }),
  }
}
export async function acknowledge(
  project: string,
  notice: string,
  csrf: string,
  signal: AbortSignal,
) {
  const r = record(
    await request(`/api/projects/${id(project)}/notices/${id(notice)}/read`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: '{}',
      signal,
    }),
    ['id', 'read_at'],
  )
  if (id(r.id) !== notice) return invalid()
  return timestamp(r.read_at)
}
