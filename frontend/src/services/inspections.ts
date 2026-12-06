import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { timestamp, versionString } from './api.ts'
import { createTransport } from './transport.ts'
import { record, text, id, invalid, choice } from './inspection-boundary.ts'

export type Inspection = components['schemas']['ExecutionResponse']
export type InspectionPlan = components['schemas']['PlanResponse']
export type InspectionPage = components['schemas']['ExecutionPageResponse']
export const inspectionStates = [
  'draft',
  'submitted',
  'awaiting_review',
  'needs_supplement',
  'cancelled',
] as const satisfies readonly Inspection['state'][]
const commonFields = [
  'id',
  'project_id',
  'version',
  'responsible_account_id',
  'responsible_actor_id',
  'assignee_account_id',
  'assignee_actor_id',
  'assignee_membership_id',
  'due_at',
  'changed_by_account_id',
  'changed_by_membership_id',
  'changed_by_authorization_version',
  'reason',
  'changed_at',
  'created_at',
  'points',
]
function common(item: Record<string, unknown>, projectId: string) {
  if (!Array.isArray(item.points) || !item.points.length || item.points.length > 20)
    return invalid()
  const points = item.points.map((value) => {
    const point = record(value, ['asset_id', 'asset_version'])
    return { asset_id: id(point.asset_id), asset_version: versionString(point.asset_version) }
  })
  if (new Set(points.map((point) => point.asset_id)).size !== points.length) return invalid()
  const result = {
    id: id(item.id),
    project_id: id(item.project_id),
    version: versionString(item.version),
    responsible_account_id: id(item.responsible_account_id),
    responsible_actor_id: id(item.responsible_actor_id),
    assignee_account_id: id(item.assignee_account_id),
    assignee_actor_id: id(item.assignee_actor_id),
    assignee_membership_id: id(item.assignee_membership_id),
    due_at: timestamp(item.due_at),
    changed_by_account_id: id(item.changed_by_account_id),
    changed_by_membership_id: id(item.changed_by_membership_id),
    changed_by_authorization_version: versionString(item.changed_by_authorization_version),
    reason: text(item.reason),
    changed_at: timestamp(item.changed_at),
    created_at: timestamp(item.created_at),
    points,
  }
  if (result.project_id !== id(projectId)) return invalid()
  return result
}
export function parseInspection(value: unknown, projectId: string, targetId?: string): Inspection {
  const item = record(value, [...commonFields, 'execution_id', 'plan_id', 'plan_version', 'state'])
  const result = {
    ...common(item, projectId),
    execution_id: id(item.execution_id),
    plan_id: id(item.plan_id),
    plan_version: versionString(item.plan_version),
    state: choice(item.state, inspectionStates),
  }
  if (result.id !== result.execution_id || (targetId && result.id !== id(targetId)))
    return invalid()
  return result
}
export function parseInspectionPlan(
  value: unknown,
  projectId: string,
  targetId: string,
  version: string,
): InspectionPlan {
  const item = record(value, [...commonFields, 'plan_id', 'code', 'name', 'scope_description'])
  const result = {
    ...common(item, projectId),
    plan_id: id(item.plan_id),
    code: text(item.code, 64),
    name: text(item.name, 200),
    scope_description: text(item.scope_description),
  }
  if (
    result.id !== result.plan_id ||
    result.id !== id(targetId) ||
    result.version !== versionString(version)
  )
    return invalid()
  return result
}
export function parseInspectionPage(value: unknown, projectId: string): InspectionPage {
  const item = record(value, ['items', 'next_cursor', 'evaluated_at'])
  if (!Array.isArray(item.items) || item.items.length > 100) return invalid()
  const items = item.items.map((row) => parseInspection(row, projectId))
  if (new Set(items.map((row) => row.id)).size !== items.length) return invalid()
  return {
    items,
    next_cursor: item.next_cursor === null ? null : text(item.next_cursor, 128),
    evaluated_at: timestamp(item.evaluated_at),
  }
}
export function createInspectionApi(request = createTransport()) {
  const base = (projectId: string) => `/api/projects/${id(projectId)}`
  return {
    async list(projectId: string, cursor: string | null, signal?: AbortSignal) {
      const query = new URLSearchParams({ limit: '100' })
      if (cursor) query.set('cursor', text(cursor, 128))
      return parseInspectionPage(
        await request(`${base(projectId)}/inspections?${query}`, { signal }),
        projectId,
      )
    },
    async detail(projectId: string, inspectionId: string, signal?: AbortSignal) {
      return parseInspection(
        await request(`${base(projectId)}/inspections/${id(inspectionId)}`, { signal }),
        projectId,
        inspectionId,
      )
    },
    async plan(projectId: string, planId: string, version: string, signal?: AbortSignal) {
      return parseInspectionPlan(
        await request(
          `${base(projectId)}/inspection-plans/${id(planId)}/versions/${versionString(version)}`,
          { signal },
        ),
        projectId,
        planId,
        version,
      )
    },
  }
}
export const inspectionApi = createInspectionApi()
