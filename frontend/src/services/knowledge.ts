import { createTransport } from './transport.ts'
import { id, invalid, postHeaders, text } from './inspection-boundary.ts'
import { timestamp, versionString } from './api.ts'
import { array, hash, nullable, selected, shape, string } from './conditions.ts'
const states = [
  'quarantined',
  'draft',
  'in_review',
  'reviewed',
  'effective',
  'withdrawn',
  'superseded',
] as const
const actions = ['revise', 'submit', 'review', 'publish', 'withdraw'] as const
const uint = (v: unknown) =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 ? v : invalid()
const bool = (v: unknown) => (typeof v === 'boolean' ? v : invalid())
const summarySchema = {
  project_id: id,
  document_id: id,
  code: string(96),
  version: versionString,
  revision: versionString,
  title: string(200),
  edition: string(200),
  source_reference: string(256),
  rights_reference: string(256),
  professional_scope: string(128),
  materials: array(string(200), 30),
  applicability: string(),
  valid_from: timestamp,
  valid_until: nullable(timestamp),
  source_sha256: hash,
  state: selected(states),
  quarantined_source: bool,
  basis: string(),
  allowed_actions: array(selected(actions), 5),
}
const fragmentSchema = {
  document_id: id,
  version: versionString,
  ordinal: uint,
  start_offset: uint,
  end_offset: uint,
  page_from: uint,
  page_to: uint,
  paragraph: uint,
  text: string(4000),
}
const summary = (v: unknown) => shape(v, summarySchema)
const fragment = (v: unknown) => {
  const f = shape(v, fragmentSchema)
  if (
    !f.ordinal ||
    f.end_offset <= f.start_offset ||
    !f.page_from ||
    f.page_to < f.page_from ||
    !f.paragraph ||
    [...f.text].length !== f.end_offset - f.start_offset
  )
    return invalid()
  return f
}
const edition = (v: unknown) =>
  shape(v, {
    ...summarySchema,
    original_text: string(524288),
    fragments: array(fragment, 2000),
    versions: array(versionString, 100000),
  })
export type KnowledgeEdition = ReturnType<typeof edition>
export type KnowledgeSummary = ReturnType<typeof summary>
export type KnowledgeAction = Exclude<(typeof actions)[number], 'revise'>
export interface SourceImport {
  code: string
  title: string
  edition: string
  source_reference: string
  rights_reference: string
  professional_scope: string
  materials: string[]
  applicability: string
  original_text: string
  valid_from: string
  valid_until: string | null
  origin: 'source'
  expected_revision: string | null
  reason: string
}
const citation = (v: unknown) => shape(v, { document: summary, fragment })
export type Citation = ReturnType<typeof citation>
const scoredHit = (v: unknown) =>
  shape(v, {
    document: summary,
    fragment,
    score: (n: unknown) => (typeof n === 'number' && Number.isFinite(n) && n >= 0 ? n : invalid()),
  })
function match(hit: Citation, p: string, d?: string, version?: string, ordinal?: number) {
  if (
    hit.document.project_id !== id(p) ||
    hit.document.document_id !== hit.fragment.document_id ||
    hit.document.version !== hit.fragment.version ||
    (d && hit.document.document_id !== id(d)) ||
    (version && hit.document.version !== versionString(version)) ||
    (ordinal !== undefined && hit.fragment.ordinal !== ordinal)
  )
    return invalid()
  return hit
}
export function createKnowledgeApi(request = createTransport()) {
  const base = (p: string) => `/api/projects/${id(p)}/knowledge`
  const path = (p: string, d: string, v: string) =>
    `${base(p)}/documents/${id(d)}/versions/${versionString(v)}`
  async function write(url: string, body: object, csrf: string, key: string, signal: AbortSignal) {
    const result = shape(
      await request(url, {
        method: 'POST',
        body: JSON.stringify(body),
        headers: postHeaders(csrf, key),
        signal,
      }),
      {
        operation_id: id,
        state: selected(['succeeded'] as const),
        result: (v: unknown) =>
          shape(v, {
            document_id: id,
            version: versionString,
            revision: versionString,
            state: selected(states),
          }),
      },
    )
    return result.result
  }
  return {
    async list(p: string, cursor: string | null, signal: AbortSignal) {
      const query = new URLSearchParams({ limit: '50' })
      if (cursor) query.set('cursor', text(cursor, 256))
      const page = shape(await request(`${base(p)}/documents?${query}`, { signal }), {
        items: array(summary, 50),
        next_cursor: nullable(string(256)),
        can_import: bool,
      })
      if (page.items.some((r) => r.project_id !== id(p))) return invalid()
      return page
    },
    async edition(p: string, d: string, v: string, signal: AbortSignal) {
      const value = edition(await request(path(p, d, v), { signal }))
      if (
        value.project_id !== id(p) ||
        value.document_id !== id(d) ||
        value.version !== versionString(v) ||
        value.fragments.some((f) => f.document_id !== id(d) || f.version !== v)
      )
        return invalid()
      return value
    },
    async search(p: string, q: string, material: string, signal: AbortSignal) {
      const params = new URLSearchParams({ q: text(q, 200), limit: '10' })
      if (material.trim()) params.set('material', text(material, 200))
      const hits = shape(await request(`${base(p)}/search?${params}`, { signal }), {
        index_version: string(100),
        evaluated_at: timestamp,
        items: array(scoredHit, 10),
      })
      for (const h of hits.items) {
        match(h, p)
        if (h.document.state !== 'effective' || h.document.quarantined_source) return invalid()
      }
      return hits
    },
    async assistance(
      p: string,
      question: string,
      material: string,
      csrf: string,
      key: string,
      signal: AbortSignal,
    ) {
      const raw = await request(`${base(p)}/assistance`, {
        method: 'POST',
        headers: postHeaders(csrf, key),
        signal,
        body: JSON.stringify({ question: text(question, 200), material: material.trim() || null }),
      })
      const result = shape(raw, {
        run_id: id,
        generator: string(100),
        prompt_version: string(100),
        rule_version: string(100),
        index_version: string(100),
        disposition: selected(['source_candidates', 'expert_review'] as const),
        reported_observation: nullable(string(2000)),
        possible_causes: array(string(), 10),
        evidence_requests: array(string(), 10),
        references: array(scoredHit, 3),
        hints: array(
          (v) =>
            shape(v, {
              rule_id: string(80),
              matched: string(200),
              context: selected(['assertion', 'reported', 'negated'] as const),
              message: string(),
            }),
          200,
        ),
        requires_expert: (v: unknown) => (v === true ? true : invalid()),
      })
      for (const hit of result.references) {
        match(hit, p)
        if (hit.document.state !== 'effective' || hit.document.quarantined_source) return invalid()
      }
      return result
    },
    async citation(p: string, d: string, v: string, n: number, signal: AbortSignal) {
      return match(
        citation(await request(`${path(p, d, v)}/fragments/${uint(n)}`, { signal })),
        p,
        d,
        v,
        n,
      )
    },
    importSource(p: string, body: SourceImport, csrf: string, key: string, signal: AbortSignal) {
      return write(base(p) + '/documents/import', body, csrf, key, signal)
    },
    async change(
      p: string,
      doc: KnowledgeEdition,
      action: KnowledgeAction,
      basis: string,
      csrf: string,
      key: string,
      signal: AbortSignal,
    ) {
      const result = await write(
        `${base(p)}/documents/${id(doc.document_id)}/${action}`,
        { expected_revision: doc.revision, version: doc.version, basis: text(basis) },
        csrf,
        key,
        signal,
      )
      if (result.document_id !== doc.document_id || result.version !== doc.version) return invalid()
      return result
    },
  }
}
export const knowledgeApi = createKnowledgeApi()
