import { createTransport } from './transport.ts'
import { record, id, text, choice, invalid } from './inspection-boundary.ts'
import { timestamp, versionString } from './api.ts'
import type { Review, SourceRef } from './review-workbench.ts'
const sha = (v: unknown) => (typeof v === 'string' && /^[a-f0-9]{64}$/.test(v) ? v : invalid())
const optional = (v: unknown) => (v === null ? null : text(v))
const rows = <T>(v: unknown, parse: (row: unknown) => T) =>
  Array.isArray(v) ? v.map(parse) : invalid()
export function parseConclusions(v: unknown, review: Review, s: SourceRef) {
  const r = record(v, [
    'review_id',
    'review_version',
    'review_state',
    'observation_id',
    'observation_version',
    'snapshot_id',
    'manifest_sha256',
    'model_runs',
    'expert_opinions',
    'interpretation',
  ])
  if (
    id(r.review_id) !== review.review_id ||
    versionString(r.review_version) !== review.version ||
    r.review_state !== review.state ||
    id(r.observation_id) !== s.observation_id ||
    versionString(r.observation_version) !== s.observation_version ||
    id(r.snapshot_id) !== s.snapshot_id ||
    sha(r.manifest_sha256) !== s.manifest_sha256
  )
    return invalid()
  const info = record(r.interpretation, ['model', 'human', 'confidence_meaning', 'scope'])
  const model_runs = rows(r.model_runs, (v) => {
    const x = record(v, [
      'id',
      'run_key',
      'model_name',
      'model_version',
      'run_state',
      'input_quality',
      'result_file_id',
      'failure_reason',
      'created_at',
      'candidates',
    ])
    return {
      id: id(x.id),
      run_key: text(x.run_key),
      model_name: text(x.model_name),
      model_version: text(x.model_version),
      run_state: choice(x.run_state, ['completed', 'failed', 'inconclusive'] as const),
      input_quality: choice(x.input_quality, ['unknown', 'usable', 'insufficient'] as const),
      result_file_id: x.result_file_id === null ? null : id(x.result_file_id),
      failure_reason: optional(x.failure_reason),
      created_at: timestamp(x.created_at),
      candidates: rows(x.candidates, (v) => {
        const c = record(v, ['candidate_id', 'candidate_key', 'label', 'confidence'])
        const confidence = c.confidence
        if (
          confidence !== null &&
          (typeof confidence !== 'number' ||
            !Number.isFinite(confidence) ||
            confidence < 0 ||
            confidence > 1)
        )
          return invalid()
        return {
          candidate_id: id(c.candidate_id),
          candidate_key: text(c.candidate_key),
          label: optional(c.label),
          confidence,
        }
      }),
    }
  })
  const expert_opinions = rows(r.expert_opinions, (v) => {
    const x = record(v, [
      'decision_id',
      'review_id',
      'review_version',
      'expert_account_id',
      'expert_actor_id',
      'created_at',
      'assessment',
      'risk_opinion',
      'basis',
      'change_description',
      'candidate_id',
    ])
    if (
      id(x.review_id) !== review.review_id ||
      BigInt(versionString(x.review_version)) > BigInt(review.version)
    )
      return invalid()
    return {
      decision_id: id(x.decision_id),
      review_id: id(x.review_id),
      review_version: versionString(x.review_version),
      expert_account_id: id(x.expert_account_id),
      expert_actor_id: id(x.expert_actor_id),
      created_at: timestamp(x.created_at),
      assessment: choice(x.assessment, [
        'undetermined',
        'needs_retest',
        'confirmed_issue',
        'false_positive',
      ] as const),
      risk_opinion: text(x.risk_opinion),
      basis: text(x.basis),
      change_description: optional(x.change_description),
      candidate_id: x.candidate_id === null ? null : id(x.candidate_id),
    }
  })
  return {
    review_id: review.review_id,
    review_version: review.version,
    review_state: review.state,
    observation_id: s.observation_id,
    observation_version: s.observation_version,
    snapshot_id: s.snapshot_id,
    manifest_sha256: s.manifest_sha256,
    model_runs,
    expert_opinions,
    interpretation: {
      model: text(info.model),
      human: text(info.human),
      confidence_meaning: text(info.confidence_meaning),
      scope: text(info.scope),
    },
  }
}
export async function readConclusions(
  project: string,
  review: Review,
  s: SourceRef,
  asExport: boolean,
  signal: AbortSignal,
) {
  const url = `/api/projects/${id(project)}/reviews/${id(review.review_id)}/versions/${versionString(review.version)}/observations/${id(s.observation_id)}/versions/${versionString(s.observation_version)}/conclusions`
  return parseConclusions(
    await createTransport()(url + (asExport ? '/export' : ''), { signal }),
    review,
    s,
  )
}
