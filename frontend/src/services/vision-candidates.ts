import { createTransport } from './transport.ts'
import { id, invalid, postHeaders, text } from './inspection-boundary.ts'
import { array, hash, nullable, selected, shape, string } from './conditions.ts'
import { timestamp, versionString } from './api.ts'

const base = (p: string) => `/api/projects/${id(p)}`
function object(v: unknown) {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return invalid()
  return v as Record<string, unknown>
}
const score = (n: unknown) =>
  typeof n === 'number' && Number.isFinite(n) && n >= 0 && n <= 1 ? n : invalid()
const natural = (n: unknown) =>
  typeof n === 'number' && Number.isSafeInteger(n) && n > 0 ? n : invalid()
const visual = (v: unknown) => {
  const r = object(v)
  if (r.requires_expert !== true || r.physical_measurement !== null || r.region !== null)
    return invalid()
  return {
    model: text(r.model_version),
    image: hash(r.image_sha256),
    score: score(r.score),
    threshold: text(r.threshold_version),
    band: selected(['candidate', 'recheck', 'not_detected'] as const)(r.band),
  }
}
const ref = (v: unknown) =>
  shape(v, { document_id: id, version: versionString, ordinal: natural, sha256: hash })
const reading = (v: unknown) => {
  const r = object(v)
  if (r.requires_expert !== true) return invalid()
  return {
    citations: array(ref, 3)(r.citations),
    requests: array(string(), 8)(r.evidence_requests),
    hints: array((h) => text(object(h).message), 200)(r.hints),
    disposition: text(r.disposition),
  }
}
const stage = (v: unknown) => {
  const r = object(v)
  if (typeof r.elapsed_ms !== 'number' || !Number.isFinite(r.elapsed_ms) || r.elapsed_ms < 0)
    return invalid()
  return {
    name: text(r.name),
    outcome: text(r.outcome),
    elapsed_ms: r.elapsed_ms,
    version: text(r.version),
  }
}
const candidate = (v: unknown) =>
  shape(v, {
    job_id: id,
    capture_id: id,
    evidence_file_id: id,
    selection_version: natural,
    result: visual,
    created_at: timestamp,
    workflow_version: nullable(string()),
    stages: nullable(array(stage, 8)),
    reading: nullable(reading),
  })
const run = (v: unknown) =>
  shape(v, {
    id,
    status: selected(['queued', 'running', 'failed', 'cancelled', 'succeeded'] as const),
    version: versionString,
    error: nullable(string()),
  })
export type VisualCandidate = ReturnType<typeof candidate>
export function createVisionApi(request = createTransport()) {
  return {
    async read(p: string, c: string, file: string, signal: AbortSignal) {
      const response = shape(
        await request(`${base(p)}/vision/captures/${id(c)}/candidates`, { signal }),
        { items: array(candidate, 100), runs: array(run, 20) },
      )
      if (response.items.some((i) => i.capture_id !== id(c) || i.evidence_file_id !== id(file)))
        return invalid()
      return response
    },
    async submit(
      p: string,
      c: string,
      question: string,
      material: string,
      csrf: string,
      key: string,
      signal: AbortSignal,
    ) {
      const response = object(
        await request(`${base(p)}/jobs`, {
          method: 'POST',
          signal,
          headers: postHeaders(csrf, key),
          body: JSON.stringify({
            job_kind: 'vision.assess',
            target_kind: 'vision_capture',
            target_id: id(c),
            payload: { question: text(question, 200), material: text(material, 200) },
            reason: '读取原图并生成有引用的复核参考',
          }),
        }),
      )
      if (
        response.project_id !== id(p) ||
        response.target_id !== id(c) ||
        response.job_kind !== 'vision.assess'
      )
        return invalid()
      return id(response.id)
    },
    async retry(
      p: string,
      job: string,
      version: string,
      csrf: string,
      key: string,
      signal: AbortSignal,
    ) {
      const response = object(
        await request(`${base(p)}/jobs/${id(job)}/retry`, {
          method: 'POST',
          signal,
          headers: postHeaders(csrf, key),
          body: JSON.stringify({
            expected_version: versionString(version),
            reason: '人工核对后重试视觉任务',
          }),
        }),
      )
      if (response.project_id !== id(p) || response.id !== id(job)) return invalid()
    },
  }
}
export const visionApi = createVisionApi()
