import { timestamp, versionString } from './api.ts'
import { createTransport } from './transport.ts'
import { array, hash, nullable, selected, shape, string, unique } from './conditions.ts'
import { id, invalid, postHeaders } from './inspection-boundary.ts'

const actions = ['save', 'submit', 'approve', 'return', 'publish', 'disable'] as const
const states = ['draft', 'in_review', 'reviewed', 'published', 'disabled'] as const
const positive = (v: unknown) =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 ? v : invalid()
const bool = (v: unknown) => (typeof v === 'boolean' ? v : invalid())
const branch = (v: unknown) =>
  shape(v, {
    fact: selected(['access', 'evidence', 'decision', 'trend', 'feedback'] as const),
    op: selected(['eq', 'ne'] as const),
    value: string(48),
  })
const step = (v: unknown) =>
  shape(v, {
    id: string(48),
    title: string(),
    kind: selected(['work', 'check', 'expert_review', 'end'] as const),
    owner: selected(['inspector', 'expert', 'manager', 'system'] as const),
    required_evidence: array(string(48), 10),
    completion: string(),
    deadline_hours: positive,
    exception: string(),
    outcome: nullable(selected(['finished', 'returned', 'blocked', 'escalated'] as const)),
    resume_at: nullable(string(48)),
    edges: array((value) => shape(value, { target: string(48), when: nullable(branch) }), 8),
  })
export function templateDefinition(v: unknown) {
  const d = shape(v, {
    family: selected(['routine_inspection', 'evidence_review', 'repeat_followup'] as const),
    name: string(),
    applicable_scope: string(),
    professional_scope: string(128),
    source_basis: array(string(), 12),
    start: string(48),
    steps: array(step, 40),
  })
  unique(d.steps, (s) => s.id)
  if (!d.steps.some((s) => s.id === d.start)) return invalid()
  return d
}
const eventSchema = {
  project_id: id,
  template_id: id,
  id,
  version: versionString,
  revision: versionString,
  active_revision: nullable(versionString),
  action: selected(['create', ...actions]),
  state: selected(states),
  account_id: id,
  actor_id: id,
  reason: string(),
  impact_scope: string(),
  affected_bindings: positive,
  request_id: id,
  created_at: timestamp,
  approval_event_id: nullable(id),
}
const summary = (v: unknown) => shape(v, { ...eventSchema, name: string() })
const detail = (v: unknown) =>
  shape(v, {
    ...eventSchema,
    content_digest: hash,
    definition: templateDefinition,
    allowed_actions: array(selected(actions), 6),
  })
export type SopSummary = ReturnType<typeof summary>
export type SopDetail = ReturnType<typeof detail>
export type SopDefinition = ReturnType<typeof templateDefinition>
export type SopAction = (typeof actions)[number]
const base = (p: string) => `/api/projects/${id(p)}/sop-templates`
export function createSopApi(request = createTransport()) {
  return {
    async list(p: string, cursor: string | null, signal: AbortSignal) {
      const params = new URLSearchParams({ limit: '50' })
      if (cursor) params.set('cursor', cursor)
      const page = shape(await request(base(p) + '?' + params, { signal }), {
        items: array(summary, 50),
        next_cursor: nullable(string(256)),
        can_create: bool,
      })
      if (page.items.some((item) => item.project_id !== id(p))) return invalid()
      unique(page.items, (i) => i.template_id)
      return page
    },
    async examples(p: string, signal: AbortSignal) {
      return array(templateDefinition, 3)(await request(base(p) + '/examples', { signal }))
    },
    async read(p: string, t: string, v: string | null, signal: AbortSignal) {
      const row = detail(
        await request(base(p) + '/' + id(t) + (v ? '/versions/' + versionString(v) : ''), {
          signal,
        }),
      )
      if (row.template_id !== id(t) || row.project_id !== id(p) || (v && row.version !== v))
        return invalid()
      return row
    },
    async diff(p: string, t: string, left: string, right: string, signal: AbortSignal) {
      const value = shape(
        await request(
          `${base(p)}/${id(t)}/differences/${versionString(left)}/${versionString(right)}`,
          { signal },
        ),
        {
          from_version: versionString,
          to_version: versionString,
          before_digest: hash,
          after_digest: hash,
          changed_steps: array(string(48), 80),
          changed_fields: array(string(48), 10),
        },
      )
      return value.from_version === left && value.to_version === right ? value : invalid()
    },
    async validate(p: string, d: unknown, csrf: string, signal: AbortSignal) {
      const reply = await request(base(p) + '/validate?diagnostics=true', {
        method: 'POST',
        headers: postHeaders(csrf, crypto.randomUUID()),
        body: JSON.stringify(d),
        signal,
      })
      if (
        typeof reply === 'object' &&
        reply !== null &&
        'valid' in reply &&
        reply.valid === false
      ) {
        const result = shape(reply, {
          valid: bool,
          issues: array((v) => shape(v, { path: string(200), message: string(200) }), 12),
        })
        if (!result.issues.length) return invalid()
        throw new Error(result.issues.map((issue) => `${issue.path}：${issue.message}`).join('；'))
      }
      const value = shape(reply, { valid: bool, step_count: positive })
      if (
        !value.valid ||
        !d ||
        typeof d !== 'object' ||
        !('steps' in d) ||
        !Array.isArray(d.steps) ||
        value.step_count !== d.steps.length
      )
        return invalid()
      return value.step_count
    },
    async write(
      p: string,
      t: string | null,
      action: SopAction | 'create',
      body: { expected_version?: string },
      csrf: string,
      key: string,
      signal: AbortSignal,
    ) {
      if ((action === 'create') !== (t === null)) return invalid()
      const target = t ? '/' + id(t) + '/' + (action === 'save' ? 'revisions' : action) : ''
      const row = shape(
        await request(base(p) + target, {
          method: 'POST',
          body: JSON.stringify(body),
          headers: postHeaders(csrf, key),
          signal,
        }),
        eventSchema,
      )
      const next =
        action === 'create' ? '1' : String(BigInt(versionString(body.expected_version)) + 1n)
      return row.project_id === id(p) &&
        (!t || row.template_id === id(t)) &&
        row.action === action &&
        row.version === next
        ? row
        : invalid()
    },
  }
}
export const sopApi = createSopApi()
