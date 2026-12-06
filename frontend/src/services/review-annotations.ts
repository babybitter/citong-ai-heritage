import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { timestamp, versionString } from './api.ts'
import { id, invalid, postHeaders, record, text } from './inspection-boundary.ts'
import { createTransport } from './transport.ts'

export type Annotation = components['schemas']['PublishedAnnotation']
export type AnnotationImage = components['schemas']['AnnotationImage']
export type SaveAnnotation = components['schemas']['SaveReviewAnnotation']
export type Point = [number, number]
export interface AnnotationScope {
  projectId: string
  reviewId: string
  reviewVersion: string
  observationId: string
  observationVersion: string
  fileId: string
}
const hash = (value: unknown) =>
  typeof value === 'string' && /^[a-f0-9]{64}$/.test(value) ? value : invalid()
const unit = (v: unknown) =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0 && v <= 1 ? v : invalid()
const positive = (v: unknown) =>
  typeof v === 'number' && Number.isSafeInteger(v) && v > 0 ? v : invalid()
export function reviewFilePath(s: AnnotationScope) {
  return `/api/projects/${id(s.projectId)}/reviews/${id(s.reviewId)}/versions/${versionString(s.reviewVersion)}/observations/${id(s.observationId)}/versions/${versionString(s.observationVersion)}/files/${id(s.fileId)}`
}
function base(s: AnnotationScope) {
  return reviewFilePath(s) + '/annotations'
}
function readGeometry(value: unknown): Annotation['geometry'] {
  const item = record(value, ['type', 'coordinates'])
  if (!Array.isArray(item.coordinates)) return invalid()
  if (item.type === 'rect' && item.coordinates.length === 4) {
    const [a, b, c, d] = item.coordinates.map(unit)
    return a < c && b < d ? { type: 'rect', coordinates: [a, b, c, d] } : invalid()
  }
  if (item.type !== 'polygon' || item.coordinates.length < 3 || item.coordinates.length > 256)
    return invalid()
  return {
    type: 'polygon',
    coordinates: item.coordinates.map((p): Point => {
      if (!Array.isArray(p) || p.length !== 2) return invalid()
      return [unit(p[0]), unit(p[1])]
    }),
  }
}
function parseImage(value: unknown, scope: AnnotationScope): AnnotationImage {
  const v = record(value, [
    'original_file_id',
    'capture_id',
    'file_id',
    'coordinate_space_id',
    'sha256',
    'width',
    'height',
    'raw_width',
    'raw_height',
    'orientation',
  ])
  const image = {
    original_file_id: id(v.original_file_id),
    capture_id: id(v.capture_id),
    file_id: id(v.file_id),
    coordinate_space_id: id(v.coordinate_space_id),
    sha256: hash(v.sha256),
    width: positive(v.width),
    height: positive(v.height),
    raw_width: positive(v.raw_width),
    raw_height: positive(v.raw_height),
    orientation: positive(v.orientation),
  }
  const swap = image.orientation >= 5
  if (
    image.original_file_id !== scope.fileId ||
    image.orientation > 8 ||
    image.width !== (swap ? image.raw_height : image.raw_width) ||
    image.height !== (swap ? image.raw_width : image.raw_height)
  )
    return invalid()
  return image
}
function parse(value: unknown, image: AnnotationImage): Annotation {
  const v = record(value, [
    'annotation_id',
    'version',
    'annotation_version_id',
    'snapshot_id',
    'manifest_sha256',
    'coordinate_space_id',
    'working_image_id',
    'geometry',
    'origin_kind',
    'label',
    'reason',
    'author_account_id',
    'created_at',
  ])
  if (
    id(v.working_image_id) !== image.file_id ||
    id(v.coordinate_space_id) !== image.coordinate_space_id ||
    (v.origin_kind !== 'human' && v.origin_kind !== 'model')
  )
    return invalid()
  return {
    annotation_id: id(v.annotation_id),
    version: versionString(v.version),
    annotation_version_id: id(v.annotation_version_id),
    snapshot_id: id(v.snapshot_id),
    manifest_sha256: hash(v.manifest_sha256),
    coordinate_space_id: image.coordinate_space_id,
    working_image_id: image.file_id,
    geometry: readGeometry(v.geometry),
    origin_kind: v.origin_kind,
    label: text(v.label, 200),
    reason: text(v.reason),
    author_account_id: id(v.author_account_id),
    created_at: timestamp(v.created_at),
  }
}
export const createAnnotationApi = (request = createTransport()) => ({
  async page(s: AnnotationScope, cursor: string | null, signal: AbortSignal) {
    const query = new URLSearchParams({ limit: '50' })
    if (cursor) query.set('cursor', text(cursor, 256))
    const page = record(await request(base(s) + '?' + query, { signal }), [
      'source_snapshot_id',
      'image',
      'items',
      'next_cursor',
    ])
    const image = parseImage(page.image, s)
    if (!Array.isArray(page.items) || page.items.length > 50) return invalid()
    return {
      source: id(page.source_snapshot_id),
      image,
      items: page.items.map((v) => parse(v, image)),
      next: page.next_cursor === null ? null : text(page.next_cursor, 256),
    }
  },
  async revision(
    s: AnnotationScope,
    image: AnnotationImage,
    annotation: string,
    version: string,
    signal: AbortSignal,
  ) {
    const row = parse(
      await request(base(s) + `/${id(annotation)}/versions/${versionString(version)}`, { signal }),
      image,
    )
    return row.annotation_id === annotation && row.version === version ? row : invalid()
  },
  async save(
    s: AnnotationScope,
    image: AnnotationImage,
    body: SaveAnnotation,
    csrf: string,
    key: string,
    signal: AbortSignal,
  ) {
    const row = parse(
      await request(base(s), {
        method: 'POST',
        headers: postHeaders(csrf, key),
        body: JSON.stringify(body),
        signal,
      }),
      image,
    )
    if (
      row.origin_kind !== 'human' ||
      (body.annotation_id && row.annotation_id !== body.annotation_id) ||
      BigInt(row.version) !== BigInt(body.expected_version ?? '0') + 1n
    )
      return invalid()
    return row
  },
})
export const annotationApi = createAnnotationApi()
