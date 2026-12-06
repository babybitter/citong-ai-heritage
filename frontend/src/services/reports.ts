import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { versionString, timestamp } from './api.ts'
import { id, invalid, postHeaders, record, text } from './inspection-boundary.ts'
import { createTransport } from './transport.ts'
import { metrics } from './report-batches.ts'
import { validateReportMeasurement } from './measurement.ts'

type S = components['schemas']
export type ReportDetails = S['ReportDocument']
export type ReportText = S['ReportText']
export type ReportEntry = S['ReportSummary']
export type Generate = S['GenerateReport']
export type Change = S['ReportChange']
export const reportStates: Record<ReportEntry['state'], string> = {
  draft: '草稿',
  in_review: '待复核',
  reviewed: '已复核',
  published: '已发布',
}
const summaryFields = ['report_id', 'code', 'version', 'edition', 'state', 'title', 'created_at']
function summary(v: Record<string, unknown>): ReportEntry {
  if (typeof v.state !== 'string' || !Object.hasOwn(reportStates, v.state)) return invalid()
  return {
    report_id: id(v.report_id),
    code: text(v.code, 64),
    version: versionString(v.version),
    edition: versionString(v.edition),
    state: v.state as ReportEntry['state'],
    title: text(v.title, 200),
    created_at: timestamp(v.created_at),
  }
}
function digest(value: unknown) {
  return typeof value === 'string' && /^[a-f0-9]{64}$/.test(value) ? value : invalid()
}
export function validateReportCitation(citation: unknown): void {
  const baseFields = ['title', 'version', 'location', 'excerpt', 'limitations']
  if (citation && typeof citation === 'object' && 'document_id' in citation) {
    const c = record(citation, [
      ...baseFields,
      'document_id',
      'ordinal',
      'edition',
      'source_reference',
      'rights_reference',
      'source_sha256',
      'page_from',
      'page_to',
      'paragraph',
      'start_offset',
      'end_offset',
    ])
    id(c.document_id)
    versionString(c.version)
    digest(c.source_sha256)
    for (const field of [
      'title',
      'location',
      'excerpt',
      'limitations',
      'edition',
      'source_reference',
      'rights_reference',
    ])
      text(c[field], 4000)
    const numeric = [
      'ordinal',
      'page_from',
      'page_to',
      'paragraph',
      'start_offset',
      'end_offset',
    ] as const
    for (const field of numeric) {
      if (
        typeof c[field] !== 'number' ||
        !Number.isSafeInteger(c[field]) ||
        c[field] < (field === 'start_offset' ? 0 : 1)
      )
        return invalid()
    }
    if (
      Number(c.ordinal) > 2000 ||
      Number(c.page_to) < Number(c.page_from) ||
      Number(c.end_offset) - Number(c.start_offset) !== [...String(c.excerpt)].length
    )
      return invalid()
  } else {
    const c = record(citation, baseFields)
    Object.values(c).forEach((v) => text(v))
  }
}

export function citationInput(
  citation: ReportDetails['snapshot']['content']['citations'][number],
): ReportText['citations'][number] {
  return 'document_id' in citation
    ? { document_id: citation.document_id, version: citation.version, ordinal: citation.ordinal }
    : citation
}
function details(raw: unknown, identity?: string, version?: string): ReportDetails {
  const v = record(raw, [
    ...summaryFields,
    'source_review_id',
    'source_review_version',
    'content_digest',
    'predecessor_digest',
    'changed_by_account_id',
    'changed_by_actor_id',
    'reviewer_actor_id',
    'reason',
    'snapshot',
  ])
  const head = summary(v),
    snap = record(v.snapshot, [
      'report_id',
      'edition',
      'predecessor_digest',
      'template',
      'content',
      'source',
      ...(v.snapshot && typeof v.snapshot === 'object' && 'periodic' in v.snapshot
        ? ['periodic']
        : []),
    ])
  if (snap.periodic != null) {
    const extra = record(snap.periodic, [
      'batch_id',
      'template',
      'time_zone',
      'metrics_digest',
      'statistics',
    ])
    id(extra.batch_id)
    if (
      extra.time_zone !== 'Asia/Shanghai' ||
      !['daily', 'periodic'].includes(String(extra.template)) ||
      metrics(extra.statistics).digest !== extra.metrics_digest
    )
      return invalid()
  }
  const template = record(snap.template, ['id', 'version'])
  if (
    template.id !== 'inspection-report' ||
    template.version !== '1' ||
    id(snap.report_id) !== head.report_id ||
    versionString(snap.edition) !== head.edition ||
    snap.predecessor_digest !== v.predecessor_digest ||
    (identity && head.report_id !== identity) ||
    (version && head.version !== version)
  )
    return invalid()
  const content = record(snap.content, [
    'title',
    'scope',
    'audience',
    'body',
    'limitations',
    'citations',
  ])
  if (
    content.title !== head.title ||
    typeof content.body !== 'string' ||
    content.body.length > 50000 ||
    !Array.isArray(content.citations) ||
    content.citations.length > 30
  )
    return invalid()
  text(content.scope)
  text(content.audience, 200)
  text(content.limitations)
  content.citations.forEach(validateReportCitation)
  const source = record(snap.source, [
    'review_id',
    'review_version',
    'state',
    'professional_scope',
    'evidence_fingerprint',
    'contributors',
    'decision',
    'observations',
    'execution_id',
    'component_id',
  ])
  if (
    id(source.review_id) !== id(v.source_review_id) ||
    versionString(source.review_version) !== versionString(v.source_review_version) ||
    !Array.isArray(source.observations) ||
    !source.observations.length
  )
    return invalid()
  for (const ob of source.observations) {
    const o = record(ob, [
      'observation_id',
      'observation_version',
      'point_id',
      'point_version',
      'description',
      'limitations',
      'observed_at',
      'evidence',
      'annotation_snapshots',
      'risk',
      ...(ob && typeof ob === 'object' && 'measurements' in ob ? ['measurements'] : []),
    ])
    id(o.observation_id)
    id(o.point_id)
    versionString(o.point_version)
    versionString(o.observation_version)
    if (!Array.isArray(o.annotation_snapshots)) return invalid()
    for (const frozen of [o.evidence, ...o.annotation_snapshots]) {
      const e = record(frozen, ['snapshot_id', 'manifest_sha256', 'files', 'annotations'])
      id(e.snapshot_id)
      digest(e.manifest_sha256)
      if (!Array.isArray(e.files) || !e.files.length || !Array.isArray(e.annotations))
        return invalid()
      for (const f of e.files) {
        id(f.file_id)
        id(f.capture_id)
        digest(f.sha256)
      }
      for (const a of e.annotations) {
        id(a.annotation_id)
        versionString(a.version)
        id(a.coordinate_space_id)
      }
      if (frozen === o.evidence && 'measurements' in o) {
        if (!Array.isArray(o.measurements)) return invalid()
        const originals = new Set<string>(e.files.map((f) => id(f.file_id)))
        for (const record of o.measurements)
          validateReportMeasurement(
            record,
            id(e.snapshot_id),
            originals,
            versionString(source.review_version),
          )
      }
    }
    if (
      !o.risk ||
      typeof o.risk !== 'object' ||
      !('expert_opinions' in o.risk) ||
      !Array.isArray(o.risk.expert_opinions)
    )
      return invalid()
  }
  digest(v.content_digest)
  id(v.changed_by_account_id)
  id(v.changed_by_actor_id)
  if (v.reviewer_actor_id !== null) id(v.reviewer_actor_id)
  return raw as ReportDetails
}
export const createReportApi = (request = createTransport()) => {
  const base = (project: string) => '/api/projects/' + id(project) + '/reports'
  function page(raw: unknown) {
    const r = record(raw, ['items', 'next_cursor'])
    if (!Array.isArray(r.items) || r.items.length > 100) return invalid()
    return {
      items: r.items.map((v) => summary(record(v, summaryFields))),
      next_cursor: r.next_cursor === null ? null : text(r.next_cursor, 256),
    }
  }
  return {
    async list(project: string, published: boolean, cursor: string | null, signal: AbortSignal) {
      const q = new URLSearchParams({ published: String(published), limit: '30' })
      if (cursor) q.set('cursor', cursor)
      return page(await request(base(project) + '?' + q, { signal }))
    },
    async history(
      project: string,
      report: string,
      published: boolean,
      before: string | null,
      signal: AbortSignal,
    ) {
      const q = new URLSearchParams({ published: String(published), limit: '30' })
      if (before) q.set('before', versionString(before))
      return page(await request(base(project) + '/' + id(report) + '/versions?' + q, { signal }))
    },
    async read(
      project: string,
      report: string,
      version: string | undefined,
      published: boolean,
      signal: AbortSignal,
    ) {
      return details(
        await request(
          base(project) +
            '/' +
            id(report) +
            (version ? '/versions/' + versionString(version) : '') +
            '?published=' +
            published,
          { signal },
        ),
        report,
        version,
      )
    },
    async write(
      project: string,
      report: string | null,
      body: Generate | Change,
      key: string,
      csrf: string,
      signal: AbortSignal,
    ) {
      return details(
        await request(base(project) + (report ? '/' + id(report) + '/commands' : ''), {
          method: 'POST',
          headers: postHeaders(csrf, key),
          body: JSON.stringify(body),
          signal,
        }),
        report ?? undefined,
      )
    },
    exportPath(project: string, report: string, version: string, published: boolean) {
      return (
        base(project) +
        '/' +
        id(report) +
        '/versions/' +
        versionString(version) +
        '/export?published=' +
        published
      )
    },
  }
}
export const reportApi = createReportApi()
