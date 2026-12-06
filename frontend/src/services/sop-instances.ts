import { createTransport } from './transport.ts'
import { id, invalid, postHeaders } from './inspection-boundary.ts'
import { timestamp, versionString } from './api.ts'
import { array, hash, nullable, selected, string } from './conditions.ts'
import { templateDefinition } from './sop-templates.ts'

export const instanceStates = {
  running: '执行中',
  waiting_human: '等待签认',
  paused: '已暂停',
  failed: '失败',
  completed: '已完成',
  cancelled: '已取消',
  escalated: '已升级',
}
export const subjectKinds = {
  inspection: '巡检',
  observation: '观察',
  followup: '复查',
  condition: '长期事项',
}
export const instanceActions = {
  advance: '提交步骤',
  resume: '恢复',
  retry: '重试自动检查',
  escalate: '升级实例',
  cancel: '取消实例',
  human_reassign: '改派',
  human_pause: '暂停',
  human_supplement: '补充证据',
  human_sign: '提交签认',
  human_escalate: '升级人工节点',
}
export type Action = keyof typeof instanceActions
const number = (v: unknown) =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 ? v : invalid()
const record = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : invalid()
const enumKey = <T extends Record<string, string>>(values: T, v: unknown) =>
  selected(Object.keys(values) as (keyof T & string)[])(v)
const list = (v: unknown) => (Array.isArray(v) ? v.map(record) : invalid())
const optionalText = nullable(string(2048))
const ref = (v: unknown) => {
  const r = record(v)
  return {
    kind: string(64)(r.evidence_kind),
    id: id(r.ref_id),
    version: nullable(versionString)(r.ref_version ?? null),
  }
}
function parseInstance(v: unknown, project: string, expected?: string) {
  const r = record(v)
  if (id(r.project_id) !== project || (expected && r.id !== expected)) return invalid()
  const steps = list(r.steps).map((s) => ({
    generation: number(s.step_generation),
    step: string(48)(s.step_id),
    status: string(40)(s.status),
    humanToken: versionString(s.human_token),
    refs: array(ref, 100000)(s.evidence_refs),
    decision: optionalText(s.decision_reason),
    entered: timestamp(s.entered_at),
    assignee: nullable(id)(s.assignee_account_id),
  }))
  const generation = number(r.step_generation)
  if (
    !steps.length ||
    steps.at(-1)?.generation !== generation ||
    steps.at(-1)?.step !== r.current_step_id
  )
    return invalid()
  return {
    id: id(r.id),
    template: id(r.template_id),
    revision: versionString(r.template_revision),
    digest: hash(r.template_content_digest),
    version: versionString(r.version),
    subject: id(r.subject_id),
    subjectKind: enumKey(subjectKinds, r.subject_kind),
    subjectVersion: versionString(r.subject_version),
    status: enumKey(instanceStates, r.status),
    current: string(48)(r.current_step_id),
    generation,
    steps,
    job: nullable(id)(r.active_job_id),
    reason:
      optionalText(r.failure_reason) ||
      optionalText(r.cancel_reason) ||
      optionalText(r.escalation_reason) ||
      optionalText(r.terminal_outcome),
  }
}
export type Instance = ReturnType<typeof parseInstance>
const request = createTransport()
const base = (project: string) => `/api/projects/${id(project)}/sop-instances`
export const instancesApi = {
  async list(project: string, cursor: string | null, signal: AbortSignal) {
    const params = new URLSearchParams({ limit: '50' })
    if (cursor) params.set('cursor', cursor)
    const page = record(await request(base(project) + '?' + params, { signal }))
    return {
      items: list(page.items).map((r) => parseInstance(r, project)),
      cursor: optionalText(page.next_cursor),
      canCreate: typeof page.can_create === 'boolean' ? page.can_create : invalid(),
    }
  },
  async read(project: string, i: string, signal: AbortSignal) {
    const path = base(project) + '/' + id(i)
    const [result, rs, ev, hs] = await Promise.all([
      request(path, { signal }),
      request(path + '/rule-replays', { signal }),
      request(path + '/events', { signal }),
      request(path + '/human-decisions', { signal }),
    ])
    const instance = parseInstance(result, project, i),
      replay = record(rs),
      events = record(ev),
      human = record(hs)
    if (
      replay.project_id !== project ||
      [replay, events, human].some((r) => r.instance_id !== i) ||
      replay.template_content_digest !== instance.digest
    )
      return invalid()
    if (replay.instance_version !== instance.version)
      throw new Error('实例已发生变化，请刷新后继续。')
    return {
      instance,
      definition: templateDefinition(replay.definition),
      actions: array((v) => enumKey(instanceActions, v), 10)(replay.available_actions),
      replays: list(replay.items).map((r) => ({
        event: id(r.event_id),
        generation: number(r.generation),
        from: string(48)(r.from_step_id),
        target: string(48)(r.recorded_target),
        actual: optionalText(r.replayed_target),
        verdict: selected(['matched', 'different', 'historical', 'unsupported'] as const)(
          r.verdict,
        ),
        facts: Object.entries(record(r.facts)).map(([k, v]) => [k, string(48)(v)]),
        version: optionalText(r.rule_version),
        predicate: r.predicate ? record(r.predicate) : null,
      })),
      events: list(events.items).map((e) => ({
        id: id(e.id),
        type: string(64)(e.event_type),
        at: timestamp(e.occurred_at),
        actor: nullable(id)(e.actor_account_id),
        job: nullable(id)(e.job_id),
        step: string(48)(e.step_id),
        reason: optionalText(record(e.detail).reason ?? null),
      })),
      decisions: list(human.items).map((h) => ({
        id: id(h.id),
        opinion: string()(h.opinion),
        reason: string()(h.reason),
        outcome: optionalText(h.decision_outcome),
        actor: id(h.actor_account_id),
        at: timestamp(h.occurred_at),
      })),
    }
  },
  async write(
    project: string,
    i: string | null,
    action: Action | 'create',
    body: object,
    csrf: string,
    key: string,
    signal: AbortSignal,
  ) {
    if ((action === 'create') !== (i === null)) return invalid()
    const path = base(project) + (i ? '/' + id(i) + '/' + action.replaceAll('_', '-') : '')
    return parseInstance(
      await request(path, {
        method: 'POST',
        headers: postHeaders(csrf, key),
        body: JSON.stringify(body),
        signal,
      }),
      project,
      i || undefined,
    )
  },
}
export type InstanceDetail = Awaited<ReturnType<typeof instancesApi.read>>
