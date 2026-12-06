import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { timestamp, versionString } from './api.ts'
import { choice, id, invalid, record, text } from './inspection-boundary.ts'
import { createTransport } from './transport.ts'
import type { Observation } from './conditions.ts'

export type Review = components['schemas']['ReviewResponse']
export type ReviewDecision = components['schemas']['ReviewDecisionResponse']
export type ObservationReviewItem = components['schemas']['ObservationReviewItem']
export type ObservationReviewPage = components['schemas']['ObservationReviewPage']
export const reviewStates = [
  'assigned',
  'in_review',
  'confirmed',
  'corrected',
  'false_positive',
  'needs_evidence',
  'disputed',
] as const
export const reviewLabels: Record<Review['state'], string> = {
  assigned: '已分派',
  in_review: '复核中',
  confirmed: '人工确认',
  corrected: '人工修正',
  false_positive: '判为误报',
  needs_evidence: '待补证',
  disputed: '有争议',
}
type Parser<T> = (value: unknown) => T
function shape<S extends Record<string, Parser<unknown>>>(value: unknown, schema: S) {
  const source = record(value, Object.keys(schema))
  return Object.fromEntries(
    Object.entries(schema).map(([key, parse]) => [key, parse(source[key])]),
  ) as { [K in keyof S]: ReturnType<S[K]> }
}
const nullable =
  <T>(parse: Parser<T>): Parser<T | null> =>
  (value) =>
    value === null ? null : parse(value)
const string =
  (max: number): Parser<string> =>
  (value) =>
    text(value, max)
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
const sourceSchema = {
  observation_id: id,
  observation_version: versionString,
  execution_id: id,
  snapshot_id: id,
  manifest_sha256: hash,
  point_id: id,
  point_version: versionString,
}
function parseReview(value: unknown, project: string, observation: Observation): Review {
  const result = shape(value, {
    project_id: id,
    review_id: id,
    version: versionString,
    state: selected(reviewStates),
    kind: selected(['inspection'] as const),
    execution_id: id,
    component_id: none,
    expert_account_id: id,
    expert_actor_id: id,
    professional_scope: string(128),
    evidence_fingerprint: hash,
    decision_id: id,
    created_at: timestamp,
    submitted_version: versionString,
    inspection_version: versionString,
    predecessor_review_id: nullable(id),
    predecessor_version: nullable(versionString),
    predecessor_decision_id: nullable(id),
    operation_id: id,
    changed_by_account_id: id,
    changed_by_actor_id: id,
    reason: string(2000),
    valid_from: timestamp,
    valid_until: timestamp,
    condition_command: none,
    sources: array((value) => shape(value, sourceSchema), 200),
  })
  const exact = result.sources.filter(
    (source) =>
      source.observation_id === observation.observation_id &&
      source.observation_version === observation.version,
  )
  if (
    result.project_id !== id(project) ||
    result.execution_id !== observation.execution_id ||
    exact.length !== 1 ||
    exact[0].execution_id !== observation.execution_id ||
    exact[0].snapshot_id !== observation.snapshot_id ||
    exact[0].manifest_sha256 !== observation.manifest_sha256 ||
    exact[0].point_id !== observation.point_id ||
    exact[0].point_version !== observation.point_version ||
    new Set(
      result.sources.map((source) => source.observation_id + ':' + source.observation_version),
    ).size !== result.sources.length
  )
    return invalid()
  return result
}
function parseDecision(value: unknown, review: Review): ReviewDecision {
  const result = shape(value, {
    id,
    project_id: id,
    review_id: id,
    review_version: versionString,
    operation_id: id,
    outcome: selected(['confirmed', 'corrected', 'false_positive', 'needs_evidence'] as const),
    opinion: string(2000),
    reason: string(2000),
    missing_items: array((value) => shape(value, { point_id: id, requirement: string(400) }), 20),
    expert_account_id: id,
    expert_actor_id: id,
    professional_scope: string(128),
    evidence_fingerprint: hash,
    created_at: timestamp,
  })
  if (
    result.id !== review.decision_id ||
    result.project_id !== review.project_id ||
    result.review_id !== review.review_id ||
    result.review_version !== review.version ||
    result.operation_id !== review.operation_id ||
    result.outcome !== review.state ||
    result.expert_account_id !== review.expert_account_id ||
    result.expert_actor_id !== review.expert_actor_id ||
    result.professional_scope !== review.professional_scope ||
    result.evidence_fingerprint !== review.evidence_fingerprint ||
    (result.outcome === 'needs_evidence') !== result.missing_items.length > 0 ||
    new Set(result.missing_items.map((item) => item.point_id)).size !== result.missing_items.length
  )
    return invalid()
  return result
}
export function parseObservationReviews(
  value: unknown,
  project: string,
  observation: Observation,
): ObservationReviewPage {
  if (observation.project_id !== id(project)) return invalid()
  const page = shape(value, {
    items: array((value) => {
      const item = record(value, [
        'review',
        'decision',
        'current_review_version',
        'current_review_state',
      ])
      const review = parseReview(item.review, project, observation)
      const decision = parseDecision(item.decision, review)
      const current_review_version = versionString(item.current_review_version)
      const current_review_state = choice(item.current_review_state, reviewStates)
      if (
        BigInt(current_review_version) < BigInt(review.version) ||
        (current_review_version === review.version && current_review_state !== review.state)
      )
        return invalid()
      return { review, decision, current_review_version, current_review_state }
    }, 100),
    next_cursor: nullable(string(256)),
    evaluated_at: timestamp,
  })
  if (new Set(page.items.map((item) => item.decision.id)).size !== page.items.length)
    return invalid()
  return page
}
export function createObservationReviewApi(request = createTransport()) {
  return async (
    project: string,
    observation: Observation,
    cursor: string | null,
    signal: AbortSignal,
  ) => {
    const query = new URLSearchParams({ limit: '50' })
    if (cursor) query.set('cursor', text(cursor, 256))
    return parseObservationReviews(
      await request(
        `/api/projects/${id(project)}/inspections/${id(observation.execution_id)}/observations/${id(observation.observation_id)}/versions/${versionString(observation.version)}/reviews?${query}`,
        { signal },
      ),
      project,
      observation,
    )
  }
}
export const readObservationReviews = createObservationReviewApi()
