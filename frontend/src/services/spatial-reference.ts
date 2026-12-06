import { versionString } from './api.ts'
import { choice, id, invalid, record, text } from './inspection-boundary.ts'
import { createTransport } from './transport.ts'

type Pair = [number, number]
function coordinate(raw: unknown): Pair {
  if (!Array.isArray(raw) || raw.length !== 2) return invalid()
  const [lng, lat] = raw
  if (!Number.isFinite(lng) || Math.abs(lng) > 180 || !Number.isFinite(lat) || Math.abs(lat) > 90)
    return invalid()
  return [lng, lat]
}
function line(raw: unknown) {
  if (!Array.isArray(raw) || raw.length < 2 || raw.length > 2048) return invalid()
  return raw.map(coordinate)
}
function ring(raw: unknown) {
  const points = line(raw)
  if (
    points.length < 4 ||
    points[0]!.join() !== points.at(-1)!.join() ||
    new Set(points.map((p) => p.join())).size < 3
  )
    return invalid()
  return points
}
function webUrl(raw: unknown) {
  const url = new URL(text(raw, 2083))
  if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return invalid()
  return url.href
}
function feature(raw: unknown) {
  const f = record(raw, ['id', 'label', 'status', 'source_url', 'basis', 'geometry'])
  const g = record(f.geometry, ['type', 'coordinates'])
  const kind = choice(g.type, ['LineString', 'Polygon'] as const)
  let paths: Pair[][]
  if (kind === 'LineString') paths = [line(g.coordinates)]
  else {
    if (!Array.isArray(g.coordinates) || !g.coordinates.length || g.coordinates.length > 32)
      return invalid()
    paths = g.coordinates.map(ring)
  }
  return {
    id: text(f.id, 160),
    label: text(f.label, 160),
    status: choice(f.status, ['public_reference', 'proposed_for_field_check'] as const),
    source: webUrl(f.source_url),
    basis: text(f.basis, 1200),
    kind,
    paths,
  }
}
export function parseSpatialReference(
  raw: unknown,
  project: string,
  asset: string,
  version: string,
) {
  const response = record(raw, ['project_id', 'asset_id', 'asset_version', 'reference'])
  if (
    id(response.project_id) !== project ||
    id(response.asset_id) !== asset ||
    versionString(response.asset_version) !== version
  )
    return invalid()
  if (response.reference === null) return null
  const r = record(response.reference, ['note', 'attribution', 'license_url', 'features'])
  if (!Array.isArray(r.features) || !r.features.length || r.features.length > 48) return invalid()
  const features = r.features.map(feature)
  if (new Set(features.map((f) => f.id)).size !== features.length) return invalid()
  return {
    note: text(r.note, 1200),
    attribution: text(r.attribution, 160),
    license: webUrl(r.license_url),
    features,
  }
}
const request = createTransport()
export async function readSpatialReference(
  project: string,
  asset: string,
  version: string,
  signal: AbortSignal,
) {
  const path = `/api/projects/${id(project)}/assets/${id(asset)}/versions/${versionString(version)}/spatial-reference`
  return parseSpatialReference(await request(path, { signal }), project, asset, version)
}
