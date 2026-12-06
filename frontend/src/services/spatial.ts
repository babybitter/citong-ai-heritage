import { timestamp, versionString } from './api.ts'
import { assetApi } from './assets.ts'
import { id, invalid, record, text } from './inspection-boundary.ts'
import { createTransport } from './transport.ts'

function number(value: unknown) {
  return typeof value === 'number' && Number.isFinite(value) ? value : invalid()
}
function coordinate(value: unknown) {
  if (value === null) return null
  const p = record(value, ['floor', 'frame', 'x_m', 'y_m', 'uncertainty_m', 'source_reference'])
  const uncertainty = number(p.uncertainty_m)
  if (uncertainty < 0) return invalid()
  return {
    floor: text(p.floor, 256),
    frame: text(p.frame, 256),
    x: number(p.x_m),
    y: number(p.y_m),
    uncertainty,
    source: text(p.source_reference, 256),
  }
}
function point(value: unknown) {
  const p = record(value, [
    'point_id',
    'version',
    'name',
    'code',
    'description',
    'component_id',
    'position',
  ])
  return {
    id: id(p.point_id),
    version: versionString(p.version),
    name: text(p.name),
    code: text(p.code),
    description: p.description === null ? null : text(p.description),
    component: p.component_id === null ? null : id(p.component_id),
    position: coordinate(p.position),
  }
}
export type SpatialPoint = ReturnType<typeof point>
export async function archivePoints(project: string, cursor: string | null, signal: AbortSignal) {
  const page = await assetApi.list(project, { kind: 'point', cursor }, signal)
  return {
    items: page.items.map((p) => ({
      id: p.asset_id,
      version: p.version,
      name: p.name,
      code: p.code,
      description: p.location_description,
      component: p.parent_kind === 'component' ? p.parent_id : null,
      position: null,
    })),
    next_cursor: page.next_cursor,
    evaluated_at: page.evaluated_at,
    survey: null,
  }
}
function surveyAccess(value: unknown) {
  if (value === null) return null
  const survey = record(value, ['sha256', 'checked_at', 'valid_until'])
  if (typeof survey.sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(survey.sha256)) return invalid()
  return {
    sha256: survey.sha256,
    checkedAt: timestamp(survey.checked_at),
    validUntil: timestamp(survey.valid_until),
  }
}
const request = createTransport()
export async function spatialPoints(project: string, cursor: string | null, signal: AbortSignal) {
  const params = new URLSearchParams({ limit: '50', with_survey: 'true' })
  if (cursor) params.set('cursor', cursor)
  const page = record(
    await request(`/api/projects/${id(project)}/spatial-points?${params}`, { signal }),
    ['project_id', 'items', 'next_cursor', 'evaluated_at', 'survey'],
  )
  if (id(page.project_id) !== project || !Array.isArray(page.items) || page.items.length > 50)
    return invalid()
  return {
    items: page.items.map(point),
    next_cursor: page.next_cursor === null ? null : text(page.next_cursor, 128),
    evaluated_at: timestamp(page.evaluated_at),
    survey: surveyAccess(page.survey),
  }
}
export async function pointObservations(
  project: string,
  target: string,
  cursor: string | null,
  signal: AbortSignal,
) {
  const query = cursor ? '?' + new URLSearchParams({ cursor }) : ''
  const page = record(
    await request(
      `/api/projects/${id(project)}/spatial-points/${id(target)}/observations${query}`,
      { signal },
    ),
    ['project_id', 'point_id', 'items', 'next_cursor', 'evaluated_at'],
  )
  if (
    id(page.project_id) !== project ||
    id(page.point_id) !== target ||
    !Array.isArray(page.items) ||
    page.items.length > 10
  )
    return invalid()
  const items = page.items.map((raw: unknown) => {
    const obs = record(raw, [
      'observation_id',
      'execution_id',
      'version',
      'point_version',
      'code',
      'description',
    ])
    return {
      id: id(obs.observation_id),
      execution: id(obs.execution_id),
      version: versionString(obs.version),
      pointVersion: versionString(obs.point_version),
      code: text(obs.code),
      description: text(obs.description, 4000),
    }
  })
  return {
    items,
    next_cursor: page.next_cursor === null ? null : text(page.next_cursor, 256),
    evaluated_at: timestamp(page.evaluated_at),
  }
}
