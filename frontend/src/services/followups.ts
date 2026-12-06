import { createTransport } from './transport.ts'
import { id, invalid, postHeaders, record, text } from './inspection-boundary.ts'
import { timestamp, versionString } from './api.ts'
import { array, hash, nullable, selected, shape, string, unique } from './conditions.ts'

const states = [
  'unclaimed',
  'in_progress',
  'feedback_submitted',
  'awaiting_acceptance',
  'professionally_checked',
  'closed',
  'cancelled',
] as const
const roles = ['overall', 'context', 'detail'] as const
const nextState = {
  start: 'in_progress',
  feedback: 'feedback_submitted',
  route: 'awaiting_acceptance',
  return: 'in_progress',
  accept: 'professionally_checked',
  close: 'closed',
} as const
const role = selected(roles)
const source = (value: unknown) =>
  shape(value, {
    execution_id: id,
    observation_id: id,
    observation_version: versionString,
    snapshot_id: id,
    manifest_sha256: hash,
  })
export type FollowupSource = ReturnType<typeof source>
const requirement = (v: unknown) => shape(v, { view: string(200), role })
const view = (v: unknown) => shape(v, { view: string(200), file_id: id })
const feedback = (v: unknown) =>
  shape(v, {
    expected_version: versionString,
    reason: string(),
    observation: string(),
    limitations: string(),
    source,
    views: array(view, 20),
  })
const acceptance = (v: unknown) =>
  shape(v, {
    expected_version: versionString,
    reason: string(),
    review_id: id,
    review_version: versionString,
    decision_id: id,
  })
export function parseFollowup(value: unknown, project: string, target?: string, version?: string) {
  const result = shape(value, {
    project_id: id,
    followup_id: id,
    version: versionString,
    state: selected(states),
    condition_id: id,
    condition_version: versionString,
    point_id: id,
    point_version: versionString,
    baseline: nullable(source),
    predecessor_id: nullable(id),
    purpose: selected(['recapture', 'remeasure'] as const),
    instructions: string(),
    professional_scope: string(128),
    requirements: array(requirement, 20),
    assignee_account_id: id,
    assignee_actor_id: id,
    manager_account_id: id,
    expert_account_id: nullable(id),
    due_at: timestamp,
    overdue: (v: unknown) => (typeof v === 'boolean' ? v : invalid()),
    evaluated_at: timestamp,
    feedback: nullable(feedback),
    missing_views: array(string(200), 20),
    acceptance: nullable(acceptance),
    changed_by_account_id: id,
    changed_by_actor_id: id,
    created_at: timestamp,
    reason: string(),
  })
  if (
    result.project_id !== id(project) ||
    (target && result.followup_id !== id(target)) ||
    (version && result.version !== versionString(version)) ||
    !result.requirements.length
  )
    return invalid()
  unique(result.requirements, (r) => r.view)
  return result
}
export type Followup = ReturnType<typeof parseFollowup>
const file = (v: unknown) =>
  shape(v, {
    file_id: id,
    capture_id: id,
    sha256: hash,
    role: string(32),
    captured_at: nullable(timestamp),
    capture_time_source: selected(['manual', 'exif', 'unknown'] as const),
    scale: selected(['present', 'absent', 'unknown'] as const),
    source_kind: string(64),
  })
const annotation = (v: unknown) =>
  shape(v, { annotation_id: id, version: versionString, coordinate_space_id: id })
export function parseComparison(value: unknown, task: Followup, side: 'baseline' | 'feedback') {
  const result = shape(value, {
    project_id: id,
    followup_id: id,
    followup_version: versionString,
    source,
    observed_at: nullable(timestamp),
    description: string(),
    limitations: string(),
    files: array(file, 100),
    annotations: array(annotation, 1000),
  })
  const expected = side === 'baseline' ? task.baseline : task.feedback?.source
  if (
    !expected ||
    result.project_id !== task.project_id ||
    result.followup_id !== task.followup_id ||
    result.followup_version !== task.version ||
    (Object.keys(expected) as (keyof FollowupSource)[]).some(
      (k) => expected[k] !== result.source[k],
    )
  )
    return invalid()
  unique(result.files, (f) => f.file_id)
  return result
}
export type Comparison = ReturnType<typeof parseComparison>
export type FeedbackBody = ReturnType<typeof feedback>
export function createFollowupApi(request = createTransport()) {
  const base = (project: string) => `/api/projects/${id(project)}/followups`
  return {
    async list(
      project: string,
      condition: string | undefined,
      overdue: boolean,
      cursor: string | null,
      signal: AbortSignal,
    ) {
      const params = new URLSearchParams({ limit: '50', overdue: String(overdue) })
      if (cursor) params.set('cursor', text(cursor, 256))
      if (condition) params.set('condition_id', id(condition))
      const value = shape(await request(`${base(project)}?${params}`, { signal }), {
        items: array((v) => parseFollowup(v, project), 50),
        next_cursor: nullable(string(256)),
        evaluated_at: timestamp,
      })
      if (
        value.items.some(
          (t) => (overdue && !t.overdue) || (condition && t.condition_id !== id(condition)),
        )
      )
        return invalid()
      return value
    },
    async detail(project: string, target: string, version?: string, signal?: AbortSignal) {
      return parseFollowup(
        await request(
          `${base(project)}/${id(target)}${version ? '/versions/' + versionString(version) : ''}`,
          { signal },
        ),
        project,
        target,
        version,
      )
    },
    async comparison(task: Followup, side: 'baseline' | 'feedback', signal: AbortSignal) {
      return parseComparison(
        await request(
          `${base(task.project_id)}/${task.followup_id}/versions/${task.version}/evidence/${side}`,
          { signal },
        ),
        task,
        side,
      )
    },
    async act(
      task: Followup,
      kind: keyof typeof nextState,
      body:
        | FeedbackBody
        | {
            expected_version: string
            reason: string
            expert_account_id?: string
            decision_id?: string
            review_id?: string
            review_version?: string
          },
      csrf: string,
      key: string,
      signal: AbortSignal,
    ) {
      const envelope = record(
        await request(`${base(task.project_id)}/${task.followup_id}/${kind}`, {
          method: 'POST',
          headers: postHeaders(csrf, key),
          body: JSON.stringify(body),
          signal,
        }),
        ['operation_id', 'state', 'result'],
      )
      id(envelope.operation_id)
      const result = shape(envelope.result, {
        followup_id: id,
        version: versionString,
        state: selected(states),
      })
      if (
        envelope.state !== 'succeeded' ||
        result.followup_id !== task.followup_id ||
        BigInt(result.version) !== BigInt(task.version) + 1n ||
        result.state !== nextState[kind]
      )
        return invalid()
      return result
    },
  }
}
export const followupApi = createFollowupApi()
