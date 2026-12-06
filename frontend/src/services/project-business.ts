import { createTransport } from './transport.ts'
import { id, invalid, postHeaders } from './inspection-boundary.ts'
import { timestamp, versionString } from './api.ts'
import { array, hash, selected, shape, string } from './conditions.ts'

const request = createTransport()
const record = (v: unknown): Record<string, unknown> =>
  v !== null && typeof v === 'object' && !Array.isArray(v)
    ? (v as Record<string, unknown>)
    : invalid()
const base = (p: string) => `/api/projects/${id(p)}`
const role = selected([
  'PROJECT_MANAGER',
  'INSPECTOR',
  'EXPERT',
  'KNOWLEDGE_MANAGER',
  'VIEWER',
] as const)
const memberStatus = selected(['active', 'suspended', 'revoked'] as const)
const template = selected([
  'inspection-reading-template-v1',
  'inspection-measurement-template-v1',
] as const)
const model = selected(['manual', 'crack-ch-linear-v1', 'crack-ch-linear-wide-gray-v1'] as const)
const flag = (v: unknown) => (typeof v === 'boolean' ? v : invalid())
const unit = (v: unknown) =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0 && v <= 1 ? v : invalid()
const nat = (v: unknown) =>
  typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 ? v : invalid()
const version0 = (v: unknown) => (v === '0' ? '0' : versionString(v))
const member = (v: unknown) =>
  shape(v, {
    member_id: id,
    account_id: id,
    display_name: string(),
    version: versionString,
    status: memberStatus,
    role_codes: array(role, 5),
    explicit_actions: array(string(), 50),
    changed_by_account_id: id,
    reason: string(),
    created_at: timestamp,
    editable: flag,
  })
const sample = (v: unknown) =>
  shape(v, {
    title: string(),
    condition_id: id,
    condition_version: versionString,
    review_id: id,
    review_version: versionString,
    decision_id: id,
    followup_id: id,
    followup_version: versionString,
    sample_snapshot_id: id,
    sample_hashes: array(hash, 100),
    material: string(),
    component: string(),
    environment: string(),
    matches: array(string(), 3),
    differences: array(string(), 2),
    review_state: selected(['confirmed', 'corrected'] as const),
    followup_state: selected(['professionally_checked', 'closed'] as const),
    outcome: string(),
    rights_reference: string(),
    valid_until: timestamp,
  })
export type Member = ReturnType<typeof member>
export type Case = ReturnType<typeof sample>
export const templates = {
  'inspection-reading-template-v1': '常规资料核对',
  'inspection-measurement-template-v1': '量测与原图核对',
}
export const models = {
  manual: '人工复核',
  'crack-ch-linear-v1': '石砌体研究候选 v1',
  'crack-ch-linear-wide-gray-v1': '石砌体宽灰区 v1',
}
export const roleNames = {
  PROJECT_MANAGER: '项目经理',
  INSPECTOR: '巡检员',
  EXPERT: '专家',
  KNOWLEDGE_MANAGER: '知识管理员',
  VIEWER: '查看者',
}
export const statuses = { active: '有效', suspended: '暂停', revoked: '撤销' }
export async function readCases(
  p: string,
  material: string,
  component: string,
  environment: string,
  signal: AbortSignal,
) {
  const q = new URLSearchParams({ material, component, environment })
  const r = shape(await request(base(p) + '/cases?' + q, { signal }), {
    project_id: id,
    evaluated_at: timestamp,
    items: array(sample, 200),
  })
  if (r.project_id !== p) return invalid()
  return r
}
export async function readMembers(p: string, memberId: string | null, signal: AbortSignal) {
  const suffix = memberId ? `/${id(memberId)}/history` : ''
  const r = shape(await request(base(p) + '/administration/members' + suffix, { signal }), {
    project_id: id,
    items: array(member, 100000),
  })
  if (r.project_id !== p || r.items.some((i) => memberId && i.member_id !== memberId))
    return invalid()
  return r.items
}
export async function readSettings(p: string, signal: AbortSignal) {
  const r = shape(await request(base(p) + '/administration/settings', { signal }), {
    project_id: id,
    version: version0,
    selected: template,
    history: array(
      (v) =>
        shape(v, {
          version: versionString,
          previous: template,
          selected: template,
          reason: string(),
          actor_id: id,
          created_at: timestamp,
        }),
      100000,
    ),
  })
  if (r.project_id !== p) return invalid()
  return r
}
export async function readRegistry(p: string, signal: AbortSignal) {
  const raw = record(await request(base(p) + '/vision/models', { signal }))
  const mode = shape(raw.current, { version: nat, selected: model })
  return {
    current: mode,
    research: flag(raw.research_enabled),
    cards: array((v) => {
      const card = record(v),
        metrics = record(card.metrics)
      return {
        version: model(card.version),
        scope: string()(card.scope),
        thresholds: array(unit, 2)(card.thresholds),
        weights: hash(card.weight_sha256),
        data: hash(card.data_sha256),
        evaluation: hash(card.evaluation_sha256),
        precision: unit(metrics.positive_precision),
        recall: unit(metrics.positive_recall),
        accuracy: unit(metrics.accuracy),
      }
    }, 10)(raw.models ?? [raw.model]),
    history: array((v) => {
      const h = record(v)
      return {
        version: nat(h.version),
        prior: model(h.prior),
        selected: model(h.selected),
        reason: string()(h.reason),
        created_at: timestamp(h.created_at),
        actor: h.actor_id ? id(h.actor_id) : null,
      }
    }, 100)(raw.history),
  }
}
export async function writeBusiness(
  p: string,
  path: string,
  body: object,
  csrf: string,
  key: string,
  signal: AbortSignal,
) {
  return request(base(p) + path, {
    method: 'POST',
    body: JSON.stringify(body),
    headers: postHeaders(csrf, key),
    signal,
  })
}
