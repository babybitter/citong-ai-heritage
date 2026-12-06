import { createTransport } from './transport.ts'
import { id, invalid, choice, record, text, postHeaders } from './inspection-boundary.ts'
import { timestamp, versionString } from './api.ts'
import { parseExecutionObservation } from './conditions.ts'
import type { components } from '../../../packages/contracts/src/openapi.d.ts'

type S = components['schemas']
export type ReviewState = S['ReviewSummary']['state']
export type SourceRef = S['ReviewSourceReference']
const states = [
  'assigned',
  'in_review',
  'confirmed',
  'corrected',
  'false_positive',
  'needs_evidence',
  'disputed',
] as const
export const reviewStateNames: Record<ReviewState, string> = {
  assigned: '待受理',
  in_review: '复核中',
  confirmed: '已确认',
  corrected: '已纠正',
  false_positive: '已判误报',
  needs_evidence: '已退回补证',
  disputed: '有争议',
}
const digest = (v: unknown) => {
  const value = text(v, 64)
  return /^[a-f0-9]{64}$/.test(value) ? value : invalid()
}
const nullableId = (v: unknown) => (v === null ? null : id(v))
const nullableVersion = (v: unknown) => (v === null ? null : versionString(v))
const bounded = <T>(v: unknown, parse: (item: unknown) => T, max: number): T[] =>
  Array.isArray(v) && v.length <= max ? v.map(parse) : invalid()
const summaryFields = [
  'project_id',
  'review_id',
  'version',
  'state',
  'kind',
  'execution_id',
  'component_id',
  'expert_account_id',
  'expert_actor_id',
  'professional_scope',
  'evidence_fingerprint',
  'decision_id',
  'created_at',
]
function summary(r: Record<string, unknown>, p: string) {
  const result = {
    project_id: id(r.project_id),
    review_id: id(r.review_id),
    version: versionString(r.version),
    state: choice(r.state, states),
    kind: choice(r.kind, ['inspection', 'condition'] as const),
    execution_id: nullableId(r.execution_id),
    component_id: nullableId(r.component_id),
    expert_account_id: id(r.expert_account_id),
    expert_actor_id: id(r.expert_actor_id),
    professional_scope: text(r.professional_scope, 128),
    evidence_fingerprint: digest(r.evidence_fingerprint),
    decision_id: nullableId(r.decision_id),
    created_at: timestamp(r.created_at),
  }
  if (
    result.project_id !== id(p) ||
    (result.kind === 'inspection') !== (result.execution_id !== null) ||
    (result.kind === 'condition') !== (result.component_id !== null)
  )
    return invalid()
  return result
}
function sourceReference(value: unknown): SourceRef {
  const r = record(value, [
    'observation_id',
    'observation_version',
    'execution_id',
    'snapshot_id',
    'manifest_sha256',
    'point_id',
    'point_version',
  ])
  return {
    observation_id: id(r.observation_id),
    observation_version: versionString(r.observation_version),
    execution_id: id(r.execution_id),
    snapshot_id: id(r.snapshot_id),
    manifest_sha256: digest(r.manifest_sha256),
    point_id: id(r.point_id),
    point_version: versionString(r.point_version),
  }
}
export function parseReview(value: unknown, p: string, rid: string, version?: string) {
  const r = record(value, [
    ...summaryFields,
    'submitted_version',
    'inspection_version',
    'predecessor_review_id',
    'predecessor_version',
    'predecessor_decision_id',
    'operation_id',
    'changed_by_account_id',
    'changed_by_actor_id',
    'reason',
    'valid_from',
    'valid_until',
    'condition_command',
    'sources',
  ])
  const item = summary(r, p),
    sources = bounded(r.sources, sourceReference, 200)
  if (
    item.review_id !== id(rid) ||
    (version && item.version !== versionString(version)) ||
    !sources.length ||
    (item.kind === 'inspection' && sources.some((row) => row.execution_id !== item.execution_id))
  )
    return invalid()
  return {
    ...item,
    sources,
    reason: text(r.reason),
    valid_until: timestamp(r.valid_until),
    predecessor_review_id: nullableId(r.predecessor_review_id),
    predecessor_version: nullableVersion(r.predecessor_version),
    predecessor_decision_id: nullableId(r.predecessor_decision_id),
  }
}
export type Review = ReturnType<typeof parseReview>
const dimensions = (x: unknown) =>
  typeof x === 'number' && Number.isSafeInteger(x) && x > 0 ? x : invalid()
const coordinate = (x: unknown) =>
  typeof x === 'number' && Number.isFinite(x) && x >= 0 && x <= 1 ? x : invalid()
function image(v: unknown) {
  const r = record(v, [
    'file_id',
    'original_file_id',
    'capture_id',
    'coordinate_space_id',
    'sha256',
    'width',
    'height',
  ])
  return {
    file_id: id(r.file_id),
    original_file_id: id(r.original_file_id),
    capture_id: id(r.capture_id),
    coordinate_space_id: id(r.coordinate_space_id),
    sha256: digest(r.sha256),
    width: dimensions(r.width),
    height: dimensions(r.height),
  }
}
function candidate(v: unknown) {
  const r = record(v, [
    'candidate_id',
    'candidate_key',
    'origin_kind',
    'label_hint',
    'reason',
    'region',
  ])
  const b =
    r.region === null
      ? null
      : record(r.region, ['working_image_id', 'coordinate_space_id', 'x1', 'y1', 'x2', 'y2'])
  const region = b
    ? {
        working_image_id: id(b.working_image_id),
        coordinate_space_id: id(b.coordinate_space_id),
        x1: coordinate(b.x1),
        y1: coordinate(b.y1),
        x2: coordinate(b.x2),
        y2: coordinate(b.y2),
      }
    : null
  if (region && (region.x1 >= region.x2 || region.y1 >= region.y2)) return invalid()
  return {
    candidate_id: id(r.candidate_id),
    candidate_key: text(r.candidate_key),
    origin_kind: choice(r.origin_kind, ['human', 'model'] as const),
    label_hint: r.label_hint === null ? null : text(r.label_hint),
    reason: text(r.reason),
    region,
  }
}
export type Candidate = ReturnType<typeof candidate>
export function parseReviewEvidence(v: unknown, p: string, review: Review, source: SourceRef) {
  const r = record(v, [
    'review_id',
    'review_version',
    'evidence_fingerprint',
    'observation',
    'working_images',
    'candidates',
    'next_cursor',
  ])
  const observation = parseExecutionObservation(r.observation, p, source.execution_id),
    working_images = bounded(r.working_images, image, 200),
    candidates = bounded(r.candidates, candidate, 100)
  if (
    id(r.review_id) !== review.review_id ||
    versionString(r.review_version) !== review.version ||
    digest(r.evidence_fingerprint) !== review.evidence_fingerprint ||
    observation.observation_id !== source.observation_id ||
    observation.version !== source.observation_version ||
    observation.snapshot_id !== source.snapshot_id ||
    observation.manifest_sha256 !== source.manifest_sha256 ||
    observation.point_id !== source.point_id ||
    observation.point_version !== source.point_version ||
    working_images.some(
      (i) =>
        !observation.files.some(
          (f) => f.file_id === i.original_file_id && f.capture_id === i.capture_id,
        ),
    ) ||
    new Set(working_images.map((i) => i.file_id)).size !== working_images.length ||
    candidates.some(
      (c) =>
        c.region &&
        !working_images.some(
          (i) =>
            i.file_id === c.region?.working_image_id &&
            i.coordinate_space_id === c.region.coordinate_space_id,
        ),
    ) ||
    new Set(candidates.map((c) => c.candidate_id)).size !== candidates.length
  )
    return invalid()
  return {
    observation,
    working_images,
    candidates,
    next_cursor: r.next_cursor === null ? null : text(r.next_cursor, 256),
  }
}
export type ReviewEvidence = ReturnType<typeof parseReviewEvidence>
export type Action = 'accept' | 'decisions' | 'request-evidence' | 'disputes' | 'second-opinion'
export function createReviewWorkbenchApi(request = createTransport()) {
  const base = (p: string) => `/api/projects/${id(p)}/reviews`
  return {
    async list(p: string, cursor: string | null, signal?: AbortSignal) {
      const q = new URLSearchParams({ limit: '50' })
      if (cursor) q.set('cursor', text(cursor, 256))
      const r = record(await request(`${base(p)}?${q}`, { signal }), [
        'items',
        'next_cursor',
        'evaluated_at',
      ])
      return {
        items: bounded(r.items, (v) => summary(record(v, summaryFields), p), 50),
        next_cursor: r.next_cursor === null ? null : text(r.next_cursor, 256),
        evaluated_at: timestamp(r.evaluated_at),
      }
    },
    async detail(p: string, r: string, version?: string, signal?: AbortSignal) {
      return parseReview(
        await request(
          `${base(p)}/${id(r)}${version ? '/versions/' + versionString(version) : ''}`,
          { signal },
        ),
        p,
        r,
        version,
      )
    },
    async decision(p: string, review: Review, signal?: AbortSignal) {
      if (!review.decision_id) return null
      const r = record(
        await request(`${base(p)}/${review.review_id}/decisions/${review.decision_id}`, { signal }),
        [
          'id',
          'project_id',
          'review_id',
          'review_version',
          'operation_id',
          'outcome',
          'opinion',
          'reason',
          'missing_items',
          'expert_account_id',
          'expert_actor_id',
          'professional_scope',
          'evidence_fingerprint',
          'created_at',
        ],
      )
      if (
        id(r.id) !== review.decision_id ||
        id(r.project_id) !== id(p) ||
        id(r.review_id) !== review.review_id ||
        digest(r.evidence_fingerprint) !== review.evidence_fingerprint ||
        BigInt(versionString(r.review_version)) > BigInt(review.version) ||
        id(r.expert_actor_id) !== review.expert_actor_id ||
        id(r.expert_account_id) !== review.expert_account_id
      )
        return invalid()
      return {
        id: id(r.id),
        version: versionString(r.review_version),
        outcome: choice(r.outcome, [
          'confirmed',
          'corrected',
          'false_positive',
          'needs_evidence',
        ] as const),
        opinion: text(r.opinion),
        reason: text(r.reason),
        created_at: timestamp(r.created_at),
        missing: bounded(
          r.missing_items,
          (v) => {
            const m = record(v, ['point_id', 'requirement'])
            return { point_id: id(m.point_id), requirement: text(m.requirement, 400) }
          },
          20,
        ),
      }
    },
    async evidence(
      p: string,
      review: Review,
      source: SourceRef,
      cursor: string | null,
      signal?: AbortSignal,
    ) {
      const params = new URLSearchParams({ limit: '50' })
      if (cursor) params.set('cursor', text(cursor, 256))
      const path = `${base(p)}/${id(review.review_id)}/versions/${versionString(review.version)}/observations/${id(source.observation_id)}/versions/${versionString(source.observation_version)}/evidence?${params}`
      return parseReviewEvidence(await request(path, { signal }), p, review, source)
    },
    async command(
      p: string,
      review: Review,
      action: Action,
      body: object,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      const wrapper = record(
        await request(`${base(p)}/${id(review.review_id)}/${action}`, {
          method: 'POST',
          headers: postHeaders(csrf, key),
          body: JSON.stringify(body),
          signal,
        }),
        ['operation_id', 'state', 'result'],
      )
      id(wrapper.operation_id)
      const r = record(wrapper.result, [
        'project_id',
        'review_id',
        'version',
        'state',
        'decision_id',
        'execution_id',
        'execution_version',
        'relationship_applied',
      ])
      const rid = id(r.review_id),
        version = versionString(r.version)
      const expected =
        action === 'decisions'
          ? Reflect.get(body, 'outcome')
          : {
              accept: 'in_review',
              'request-evidence': 'needs_evidence',
              disputes: 'disputed',
              'second-opinion': 'assigned',
            }[action]
      if (
        wrapper.state !== 'succeeded' ||
        r.relationship_applied !== false ||
        id(r.project_id) !== id(p) ||
        r.state !== expected ||
        (action === 'second-opinion'
          ? rid === review.review_id || version !== '1'
          : rid !== review.review_id || BigInt(version) !== BigInt(review.version) + 1n)
      )
        return invalid()
      return { review_id: rid, version, state: choice(r.state, states) }
    },
  }
}
export const reviewWorkbenchApi = createReviewWorkbenchApi()
