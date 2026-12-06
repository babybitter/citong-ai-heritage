import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { timestamp, versionString } from './api.ts'
import { createTransport } from './transport.ts'
import { record, text, id, invalid, choice } from './inspection-boundary.ts'

export type Condition = components['schemas']['ConditionResponse']
export type ConditionPage = components['schemas']['ConditionPage']
export type ConditionEvent = components['schemas']['ConditionEvent']
export type EventPage = components['schemas']['ConditionEventPage']
export type EventDetail = components['schemas']['ConditionEventResponse']
export type Link = components['schemas']['LinkResponse']
export type Candidate = components['schemas']['CandidateSource']
export type Observation = components['schemas']['ObservationResponse']
export const trackingStates = ['draft', 'tracking', 'inactive', 'archived', 'superseded'] as const
export const trackingLabels: Record<Condition['tracking_state'], string> = {
  draft: '草稿',
  tracking: '跟踪中',
  inactive: '已停用',
  archived: '已归档',
  superseded: '已有后继事项',
}
export const eventLabels: Record<ConditionEvent['event_kind'], string> = {
  create_condition: '建立事项',
  revise_condition: '修订事项',
  link: '关联观察',
  unlink: '解除关联',
  correct: '更正关联',
  merge: '合并事项',
  split: '拆分事项',
}
type Parser<T> = (value: unknown) => T
function shape<S extends Record<string, Parser<unknown>>>(value: unknown, schema: S) {
  const source = record(value, Object.keys(schema))
  return Object.fromEntries(
    Object.entries(schema).map(([key, parse]) => [key, parse(source[key])]),
  ) as {
    [K in keyof S]: ReturnType<S[K]>
  }
}
const nullable =
  <T>(parse: Parser<T>): Parser<T | null> =>
  (value) =>
    value === null ? null : parse(value)
const string =
  (max = 2000, empty = false): Parser<string> =>
  (value) =>
    empty && typeof value === 'string' && value.length <= max ? value : text(value, max)
const selected =
  <T extends string>(values: readonly T[]): Parser<T> =>
  (value) =>
    choice(value, values)
const array =
  <T>(parse: Parser<T>, max: number): Parser<T[]> =>
  (value) =>
    Array.isArray(value) && value.length <= max ? value.map(parse) : invalid()
const hash: Parser<string> = (value) =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value) ? value : invalid()
const none: Parser<null> = (value) => (value === null ? null : invalid())
function unique<T>(items: T[], key: (item: T) => string) {
  return new Set(items.map(key)).size === items.length ? items : invalid()
}
export { array, hash, nullable, selected, shape, string, unique }
const conditionSchema = {
  project_id: id,
  condition_id: id,
  code: string(64),
  version: versionString,
  component_id: id,
  component_version: versionString,
  title: string(200),
  tracking_state: selected(trackingStates),
  professional_state: none,
  event_id: id,
  created_at: timestamp,
}
const eventSchema = {
  id,
  project_id: id,
  event_kind: selected(Object.keys(eventLabels) as ConditionEvent['event_kind'][]),
  reason: string(),
  created_at: timestamp,
  author_account_id: id,
  author_membership_id: id,
  author_authorization_version: versionString,
  author_authorization_status: selected(['active'] as const),
}
const linkSchema = {
  project_id: id,
  link_id: id,
  version: versionString,
  condition_id: id,
  condition_version: versionString,
  relation_state: selected(['active', 'unlinked'] as const),
  scope_basis: string(),
  event_id: id,
  created_at: timestamp,
}
function sameProject<T extends { project_id: string }>(value: T, project: string): T {
  return value.project_id === id(project) ? value : invalid()
}
export function parseCondition(
  value: unknown,
  project: string,
  target: string,
  version?: string,
): Condition {
  const result = sameProject(shape(value, conditionSchema), project)
  return result.condition_id === id(target) &&
    (!version || result.version === versionString(version))
    ? result
    : invalid()
}
export function parseConditionPage(value: unknown, component: string): ConditionPage {
  const result = shape(value, {
    items: array(
      (value) =>
        shape(value, {
          id,
          code: string(64),
          version: versionString,
          title: string(200),
          tracking_state: selected(trackingStates),
        }),
      100,
    ),
    component_id: id,
    next_cursor: nullable(string(256)),
    evaluated_at: timestamp,
  })
  unique(result.items, (item) => item.id)
  return result.component_id === id(component) ? result : invalid()
}
export function parseEventPage(value: unknown, project: string, condition: string): EventPage {
  const result = shape(value, {
    condition_id: id,
    items: array((value) => sameProject(shape(value, eventSchema), project), 100),
    next_cursor: nullable(string(256)),
    evaluated_at: timestamp,
  })
  unique(result.items, (item) => item.id)
  return result.condition_id === id(condition) ? result : invalid()
}
export function parseLink(
  value: unknown,
  project: string,
  target?: string,
  version?: string,
): Link {
  const result = sameProject(shape(value, { ...linkSchema, candidate_id: id }), project)
  return (!target || result.link_id === id(target)) &&
    (!version || result.version === versionString(version))
    ? result
    : invalid()
}
export function parseActiveLinks(value: unknown, project: string, condition: string) {
  const result = shape(value, {
    condition_id: id,
    condition_version: versionString,
    items: array((value) => parseLink(value, project), 101),
    evaluated_at: timestamp,
  })
  unique(result.items, (item) => item.link_id)
  return result.condition_id === id(condition) &&
    result.items.every(
      (item) => item.condition_id === result.condition_id && item.relation_state === 'active',
    )
    ? result
    : invalid()
}
export function parseCandidate(value: unknown, project: string, target: string): Candidate {
  const result = sameProject(
    shape(value, {
      project_id: id,
      component_id: id,
      candidate_id: id,
      observation_id: id,
      observation_version: versionString,
      execution_id: nullable(id),
      point_id: id,
      point_version: versionString,
      origin_kind: selected(['human', 'model'] as const),
      created_at: timestamp,
    }),
    project,
  )
  return result.candidate_id === id(target) ? result : invalid()
}
export function parseEvent(
  value: unknown,
  project: string,
  target: string,
  component: string,
): EventDetail {
  const result = sameProject(
    shape(value, {
      project_id: id,
      component_id: id,
      event: (value) => sameProject(shape(value, eventSchema), project),
      condition_changes: array(
        (value) =>
          sameProject(
            shape(value, {
              project_id: id,
              condition_id: id,
              version: versionString,
              title: string(200),
              tracking_state: selected(trackingStates),
              event_id: id,
              created_at: timestamp,
            }),
            project,
          ),
        40,
      ),
      association_changes: array((value) => sameProject(shape(value, linkSchema), project), 2100),
      participants: array(
        (value) =>
          sameProject(
            shape(value, {
              project_id: id,
              event_id: id,
              condition_id: id,
              participant_role: selected(['source', 'target'] as const),
              before_version: nullable(versionString),
              after_version: versionString,
            }),
            project,
          ),
        40,
      ),
      authority: nullable((value) =>
        shape(value, {
          id,
          decision_id: id,
          decision_version: versionString,
          expert_account_id: id,
          expert_actor_id: id,
          review_assignment_id: id,
          professional_scope: string(128),
          source_reference: string(256),
          authority_reason: string(),
          proposal_fingerprint: hash,
          consumed_at: timestamp,
        }),
      ),
    }),
    project,
  )
  if (
    result.event.id !== id(target) ||
    result.component_id !== id(component) ||
    [...result.condition_changes, ...result.association_changes, ...result.participants].some(
      (item) => item.event_id !== result.event.id,
    )
  )
    return invalid()
  unique(result.condition_changes, (item) => item.condition_id + ':' + item.version)
  unique(result.association_changes, (item) => item.link_id + ':' + item.version)
  unique(result.participants, (item) => item.condition_id + ':' + item.participant_role)
  return result
}
export function parseExecutionObservation(
  value: unknown,
  project: string,
  execution: string,
): Observation {
  const result = sameProject(
    shape(value, {
      observation_id: id,
      code: string(64),
      project_id: id,
      execution_id: id,
      execution_version: versionString,
      execution_state: selected([
        'draft',
        'submitted',
        'awaiting_review',
        'needs_supplement',
        'cancelled',
      ] as const),
      version: versionString,
      point_id: id,
      point_version: versionString,
      description: string(4000),
      limitations: string(2000),
      observed_at: nullable(timestamp),
      time_certainty: selected(['unknown', 'known', 'estimated'] as const),
      source_kind: selected(['user_provided', 'design_fixture', 'field_record'] as const),
      reason: string(),
      author_account_id: id,
      author_membership_id: id,
      author_authorization_version: versionString,
      created_at: timestamp,
      snapshot_id: nullable(id),
      manifest_sha256: nullable(hash),
      evidence_state: selected(['unbound', 'bound'] as const),
      files: array(
        (value) =>
          shape(value, {
            file_id: id,
            capture_id: id,
            role: selected(['overall', 'context', 'detail'] as const),
            sha256: hash,
            source_kind: selected(['user_provided', 'generated_fixture', 'field_record'] as const),
            captured_at: nullable(timestamp),
            capture_time_source: selected(['unknown', 'exif', 'manual'] as const),
            time_certainty: selected(['unknown', 'known', 'estimated'] as const),
          }),
        20,
      ),
      missing_roles: array(selected(['overall', 'context', 'detail'] as const), 3),
    }),
    project,
  )
  if (
    result.execution_id !== id(execution) ||
    (result.evidence_state === 'bound'
      ? result.snapshot_id === null || result.manifest_sha256 === null
      : result.snapshot_id !== null ||
        result.manifest_sha256 !== null ||
        result.files.length > 0) ||
    (result.observed_at === null) !== (result.time_certainty === 'unknown') ||
    result.files.some(
      (file) =>
        (file.captured_at === null) !== (file.time_certainty === 'unknown') ||
        (file.captured_at === null) !== (file.capture_time_source === 'unknown'),
    )
  )
    return invalid()
  unique(result.files, (item) => item.file_id)
  unique(result.missing_roles, (role) => role)
  const expectedMissing = ['overall', 'context', 'detail'].filter(
    (role) => !result.files.some((file) => file.role === role),
  )
  if (
    result.missing_roles.length !== expectedMissing.length ||
    result.missing_roles.some((role) => !expectedMissing.includes(role))
  )
    return invalid()
  return result
}
export function parseObservation(value: unknown, project: string, source: Candidate): Observation {
  if (source.execution_id === null) return invalid()
  const result = parseExecutionObservation(value, project, source.execution_id)
  return result.observation_id === source.observation_id &&
    result.version === source.observation_version &&
    result.point_id === source.point_id &&
    result.point_version === source.point_version
    ? result
    : invalid()
}
export function createConditionApi(request = createTransport()) {
  const base = (project: string) => `/api/projects/${id(project)}`
  const pageQuery = (cursor: string | null) => {
    const query = new URLSearchParams({ limit: '50' })
    if (cursor) query.set('cursor', text(cursor, 256))
    return query
  }
  return {
    async list(project: string, component: string, cursor: string | null, signal?: AbortSignal) {
      const query = pageQuery(cursor)
      query.set('component_id', id(component))
      return parseConditionPage(
        await request(`${base(project)}/conditions?${query}`, { signal }),
        component,
      )
    },
    async detail(project: string, condition: string, version?: string, signal?: AbortSignal) {
      return parseCondition(
        await request(
          `${base(project)}/conditions/${id(condition)}${version ? '/versions/' + versionString(version) : ''}`,
          { signal },
        ),
        project,
        condition,
        version,
      )
    },
    async links(project: string, condition: string, signal?: AbortSignal) {
      return parseActiveLinks(
        await request(`${base(project)}/conditions/${id(condition)}/links`, { signal }),
        project,
        condition,
      )
    },
    async history(project: string, condition: string, cursor: string | null, signal?: AbortSignal) {
      return parseEventPage(
        await request(`${base(project)}/conditions/${id(condition)}/events?${pageQuery(cursor)}`, {
          signal,
        }),
        project,
        condition,
      )
    },
    async event(project: string, event: string, component: string, signal?: AbortSignal) {
      return parseEvent(
        await request(`${base(project)}/condition-events/${id(event)}`, { signal }),
        project,
        event,
        component,
      )
    },
    async link(project: string, link: string, version: string, signal?: AbortSignal) {
      return parseLink(
        await request(
          `${base(project)}/condition-links/${id(link)}/versions/${versionString(version)}`,
          { signal },
        ),
        project,
        link,
        version,
      )
    },
    async candidate(project: string, candidate: string, signal?: AbortSignal) {
      return parseCandidate(
        await request(`${base(project)}/condition-candidates/${id(candidate)}`, { signal }),
        project,
        candidate,
      )
    },
    async observation(project: string, source: Candidate, signal?: AbortSignal) {
      if (!source.execution_id) return null
      return parseObservation(
        await request(
          `${base(project)}/inspections/${id(source.execution_id)}/observations/${id(source.observation_id)}/versions/${versionString(source.observation_version)}`,
          { signal },
        ),
        project,
        source,
      )
    },
  }
}
export type ConditionApi = ReturnType<typeof createConditionApi>
export const conditionApi = createConditionApi()
