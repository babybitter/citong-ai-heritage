import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { timestamp, versionString } from './api.ts'
import { ApiFailure, UUID, createTransport } from './transport.ts'
import { ERROR_CATALOG } from './contract-runtime.ts'

export type Asset = components['schemas']['AssetResponse']
export type AssetPage = components['schemas']['AssetPageResponse']
export type AssetCommand = components['schemas']['AssetCommandResponse']
export type AssetImport = components['schemas']['AssetImportResponse']
export type CreateAsset = components['schemas']['CreateAsset']
export type ReviseAsset = components['schemas']['ReviseAsset']
export type ImportAssets = components['schemas']['ImportAssets']
export type AssetKind = Asset['kind']
export type AssetStatus = Asset['status']
export const kindLabels: Record<AssetKind, string> = {
  site: '古建',
  building: '建筑',
  component: '构件',
  point: '观察点',
}
export const statusLabels: Record<AssetStatus, string> = {
  draft: '草稿',
  active: '使用中',
  inactive: '已停用',
  archived: '已归档',
}
export const fieldLabels: Record<string, string> = {
  code: '稳定编码',
  kind: '对象类型',
  name: '名称',
  status: '状态',
  parent_id: '所属对象',
  parent_version: '所属对象',
  place_id: '古建归属',
  location_description: '位置说明',
  recapture_requirements: '复拍要求',
  source_reference: '资料来源',
  reason: '变更说明',
  expected_version: '档案版本',
  row_number: '行号',
  rows: '导入行',
  request: '该行内容',
}
export const allowedChildren: Record<AssetKind, readonly AssetKind[]> = {
  site: ['building', 'component', 'point'],
  building: ['component', 'point'],
  component: ['point'],
  point: [],
}
function invalid(): never {
  throw new ApiFailure(0, 'invalid-response')
}
function object(value: unknown, fields: readonly string[]): Record<string, unknown> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return invalid()
  const item = value as Record<string, unknown>
  if (Object.keys(item).length !== fields.length || fields.some((key) => !Object.hasOwn(item, key)))
    return invalid()
  return item
}
function text(value: unknown, max: number): string {
  if (typeof value !== 'string' || !value.trim() || value.length > max) return invalid()
  return value
}
function id(value: unknown): string {
  const result = text(value, 36)
  return UUID.test(result) ? result.toLowerCase() : invalid()
}
function choice<T extends string>(value: unknown, choices: readonly T[]): T {
  return typeof value === 'string' && choices.includes(value as T) ? (value as T) : invalid()
}
function nullableText(value: unknown, max: number): string | null {
  return value === null ? null : text(value, max)
}
const assetFields = [
  'project_id',
  'asset_id',
  'version',
  'code',
  'kind',
  'place_id',
  'name',
  'status',
  'parent_id',
  'parent_version',
  'parent_kind',
  'location_description',
  'location_verification',
  'recapture_requirements',
  'source_kind',
  'source_reference',
  'changed_by_account_id',
  'changed_by_membership_id',
  'changed_by_authorization_version',
  'changed_by_authorization_status',
  'reason',
  'changed_at',
] as const

export function parseAsset(
  value: unknown,
  projectId: string,
  assetId?: string,
  version?: string,
): Asset {
  const item = object(value, assetFields)
  const result: Asset = {
    project_id: id(item.project_id),
    asset_id: id(item.asset_id),
    version: versionString(item.version),
    code: text(item.code, 64),
    kind: choice(item.kind, ['site', 'building', 'component', 'point']),
    place_id: item.place_id === null ? null : id(item.place_id),
    name: text(item.name, 200),
    status: choice(item.status, ['draft', 'active', 'inactive', 'archived']),
    parent_id: item.parent_id === null ? null : id(item.parent_id),
    parent_version: item.parent_version === null ? null : versionString(item.parent_version),
    parent_kind:
      item.parent_kind === null
        ? null
        : choice<AssetKind>(item.parent_kind, ['site', 'building', 'component', 'point']),
    location_description: nullableText(item.location_description, 2000),
    location_verification: choice(item.location_verification, ['unknown', 'draft', 'confirmed']),
    recapture_requirements: nullableText(item.recapture_requirements, 2000),
    source_kind: choice(item.source_kind, ['user_provided', 'design_fixture', 'field_verified']),
    source_reference: text(item.source_reference, 256),
    changed_by_account_id: id(item.changed_by_account_id),
    changed_by_membership_id: id(item.changed_by_membership_id),
    changed_by_authorization_version: versionString(item.changed_by_authorization_version),
    changed_by_authorization_status: choice(item.changed_by_authorization_status, ['active']),
    reason: text(item.reason, 2000),
    changed_at: timestamp(item.changed_at),
  }
  if (
    result.project_id !== id(projectId) ||
    (assetId && result.asset_id !== id(assetId)) ||
    (version && result.version !== versionString(version)) ||
    !/^[A-Z0-9][A-Z0-9_-]{1,63}$/.test(result.code) ||
    result.parent_id === result.asset_id
  )
    return invalid()
  if (result.kind === 'site') {
    if (result.parent_id !== null || result.parent_version !== null || result.parent_kind !== null)
      return invalid()
  } else if (
    !result.parent_id ||
    !result.parent_version ||
    !result.parent_kind ||
    !allowedChildren[result.parent_kind].includes(result.kind)
  )
    return invalid()
  if ((result.kind === 'site') !== (result.place_id !== null)) return invalid()
  if (
    result.status === 'active' &&
    result.kind === 'point' &&
    (result.location_verification !== 'confirmed' ||
      !result.location_description ||
      !result.recapture_requirements)
  )
    return invalid()
  return result
}

export interface AssetQuery {
  kind?: AssetKind
  parentId?: string
  cursor?: string | null
}
export function parseAssetPage(
  value: unknown,
  projectId: string,
  query: AssetQuery = {},
  historyId?: string,
): AssetPage {
  const item = object(value, ['items', 'next_cursor', 'evaluated_at', 'can_maintain'])
  if (
    !Array.isArray(item.items) ||
    item.items.length > 100 ||
    typeof item.can_maintain !== 'boolean'
  )
    return invalid()
  const items = item.items.map((row) => parseAsset(row, projectId, historyId))
  if (
    new Set(items.map((row) => (historyId ? row.version : row.asset_id))).size !== items.length ||
    items.some(
      (row) =>
        (query.kind && row.kind !== query.kind) ||
        (query.parentId && row.parent_id !== id(query.parentId)),
    )
  )
    return invalid()
  if (
    historyId &&
    items.some(
      (row, index) => index > 0 && BigInt(row.version) <= BigInt(items[index - 1]!.version),
    )
  )
    return invalid()
  return {
    items,
    next_cursor: item.next_cursor === null ? null : text(item.next_cursor, 128),
    can_maintain: item.can_maintain,
    evaluated_at: timestamp(item.evaluated_at),
  }
}
function matchesFields(asset: Asset, input: CreateAsset | ReviseAsset) {
  const active = input.status === 'active'
  return (
    asset.name === input.name &&
    asset.status === (input.status ?? 'draft') &&
    asset.reason === input.reason &&
    asset.location_description === (input.location_description ?? null) &&
    asset.recapture_requirements === (input.recapture_requirements ?? null) &&
    asset.parent_id === (input.parent_id ?? null) &&
    asset.parent_version === (input.parent_version ?? null) &&
    ((active &&
      asset.location_verification === 'confirmed' &&
      ['field_verified', 'design_fixture'].includes(asset.source_kind)) ||
      (asset.source_reference === input.source_reference &&
        asset.location_verification === (input.location_description ? 'draft' : 'unknown') &&
        (asset.source_kind === 'user_provided' ||
          (!('code' in input) && asset.source_kind === 'design_fixture'))))
  )
}
function matchesCreate(asset: Asset, input: CreateAsset) {
  return (
    matchesFields(asset, input) &&
    asset.code === input.code &&
    asset.kind === input.kind &&
    (!input.place_id || asset.place_id === input.place_id)
  )
}
export function parseAssetCommand(
  value: unknown,
  projectId: string,
  input: CreateAsset | ReviseAsset,
  assetId?: string,
): AssetCommand {
  const item = object(value, ['operation_id', 'state', 'result'])
  if (item.state !== 'succeeded') return invalid()
  const result = parseAsset(item.result, projectId, assetId)
  if (
    'code' in input
      ? !matchesCreate(result, input) || result.version !== '1'
      : !matchesFields(result, input) ||
        result.version !== (BigInt(versionString(input.expected_version)) + 1n).toString()
  )
    return invalid()
  return { operation_id: id(item.operation_id), state: 'succeeded', result }
}
export function parseAssetImport(
  value: unknown,
  projectId: string,
  input: ImportAssets,
): AssetImport {
  const item = object(value, ['operation_id', 'state', 'rows', 'succeeded_count', 'failed_count'])
  if (
    item.state !== 'succeeded' ||
    !Array.isArray(item.rows) ||
    item.rows.length !== input.rows.length ||
    !item.rows.length ||
    item.rows.length > 100
  )
    return invalid()
  const rows = item.rows.map((value, index) => {
    const row = object(value, ['row_number', 'result', 'error'])
    const requested = input.rows[index]!
    if (
      !Number.isInteger(row.row_number) ||
      (row.row_number as number) < 1 ||
      (row.row_number as number) > 1000000 ||
      row.row_number !== requested.row_number ||
      (row.result === null) === (row.error === null)
    )
      return invalid()
    if (row.result !== null) {
      const result = parseAsset(row.result, projectId)
      const data = requested.data as CreateAsset
      if (!matchesCreate(result, data) || result.version !== '1') return invalid()
      return { row_number: requested.row_number, result, error: null }
    }
    const error = object(row.error, ['code', 'fields'])
    if (
      typeof error.code !== 'string' ||
      !Object.hasOwn(ERROR_CATALOG, error.code) ||
      !Array.isArray(error.fields) ||
      error.fields.length > 20 ||
      new Set(error.fields).size !== error.fields.length ||
      !error.fields.every((field) => typeof field === 'string' && Object.hasOwn(fieldLabels, field))
    )
      return invalid()
    return {
      row_number: requested.row_number,
      result: null,
      error: {
        code: error.code as components['schemas']['ErrorCode'],
        fields: error.fields as string[],
      },
    }
  })
  const succeeded = rows.filter((row) => row.result !== null)
  if (
    new Set(rows.map((row) => row.row_number)).size !== rows.length ||
    new Set(succeeded.map((row) => row.result!.asset_id)).size !== succeeded.length ||
    item.succeeded_count !== succeeded.length ||
    item.failed_count !== rows.length - succeeded.length
  )
    return invalid()
  return {
    operation_id: id(item.operation_id),
    state: 'succeeded',
    rows,
    succeeded_count: succeeded.length,
    failed_count: rows.length - succeeded.length,
  }
}

export interface AssetApi {
  list(projectId: string, query: AssetQuery, signal?: AbortSignal): Promise<AssetPage>
  detail(
    projectId: string,
    assetId: string,
    version: string | undefined,
    signal?: AbortSignal,
  ): Promise<Asset>
  history(
    projectId: string,
    assetId: string,
    cursor: string | null,
    signal?: AbortSignal,
  ): Promise<AssetPage>
  create(
    projectId: string,
    input: CreateAsset,
    csrf: string,
    key: string,
    signal?: AbortSignal,
  ): Promise<AssetCommand>
  revise(
    projectId: string,
    assetId: string,
    input: ReviseAsset,
    csrf: string,
    key: string,
    signal?: AbortSignal,
  ): Promise<AssetCommand>
  import(
    projectId: string,
    input: ImportAssets,
    csrf: string,
    key: string,
    signal?: AbortSignal,
  ): Promise<AssetImport>
}
export function createAssetApi(request = createTransport()): AssetApi {
  const base = (projectId: string) => `/api/projects/${id(projectId)}/assets`
  const queryString = (cursor?: string | null) => {
    const query = new URLSearchParams({ limit: '100' })
    if (cursor) query.set('cursor', text(cursor, 128))
    return query
  }
  const post = (path: string, body: unknown, csrf: string, key: string, signal?: AbortSignal) => {
    if (!/^[A-Za-z0-9_-]{43}$/.test(csrf) || !/^[A-Za-z0-9_-]{16,128}$/.test(key))
      throw new ApiFailure(0, 'invalid-response')
    return request(path, {
      method: 'POST',
      signal,
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, 'Idempotency-Key': key },
      body: JSON.stringify(body),
    })
  }
  return {
    async list(projectId, query, signal) {
      const params = queryString(query.cursor)
      if (query.kind)
        params.set('kind', choice(query.kind, ['site', 'building', 'component', 'point']))
      if (query.parentId) params.set('parent_id', id(query.parentId))
      return parseAssetPage(
        await request(`${base(projectId)}?${params}`, { signal }),
        projectId,
        query,
      )
    },
    async detail(projectId, assetId, version, signal) {
      const path =
        `${base(projectId)}/${id(assetId)}` + (version ? `/versions/${versionString(version)}` : '')
      return parseAsset(await request(path, { signal }), projectId, assetId, version)
    },
    async history(projectId, assetId, cursor, signal) {
      return parseAssetPage(
        await request(`${base(projectId)}/${id(assetId)}/versions?${queryString(cursor)}`, {
          signal,
        }),
        projectId,
        {},
        assetId,
      )
    },
    async create(projectId, input, csrf, key, signal) {
      return parseAssetCommand(
        await post(base(projectId), input, csrf, key, signal),
        projectId,
        input,
      )
    },
    async revise(projectId, assetId, input, csrf, key, signal) {
      return parseAssetCommand(
        await post(`${base(projectId)}/${id(assetId)}/revisions`, input, csrf, key, signal),
        projectId,
        input,
        assetId,
      )
    },
    async import(projectId, input, csrf, key, signal) {
      return parseAssetImport(
        await post(`${base(projectId)}/import`, input, csrf, key, signal),
        projectId,
        input,
      )
    },
  }
}
export const assetApi = createAssetApi()
