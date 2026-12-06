import type { Asset, AssetKind, CreateAsset, ReviseAsset } from '../services/assets.ts'
import { allowedChildren } from '../services/assets.ts'

export interface AssetForm {
  code: string
  kind: AssetKind
  name: string
  location: string
  recapture: string
  source: string
  reason: string
  status: 'draft' | 'inactive' | 'archived'
}
export function newAssetForm(kind: AssetKind = 'site'): AssetForm {
  return {
    code: '',
    kind,
    name: '',
    location: '',
    recapture: '',
    source: '',
    reason: '',
    status: 'draft',
  }
}
export function reviseAssetForm(asset: Asset): AssetForm {
  return {
    code: asset.code,
    kind: asset.kind,
    name: asset.name,
    location: asset.location_description ?? '',
    recapture: asset.recapture_requirements ?? '',
    source: asset.source_reference,
    reason: '',
    status: asset.status === 'active' ? 'draft' : asset.status,
  }
}
export function validateAssetForm(form: AssetForm, parent: Asset | null, editing = false) {
  const errors: Record<string, string> = {}
  if (!editing && !/^[A-Z0-9][A-Z0-9_-]{1,63}$/.test(form.code.trim()))
    errors.code = '使用 2–64 位大写字母、数字、下划线或短横线，以字母或数字开头。'
  for (const [field, key, max, label] of [
    ['name', 'name', 200, '名称'],
    ['source', 'source_reference', 256, '资料来源'],
    ['reason', 'reason', 2000, '变更说明'],
  ] as const) {
    if (!form[field].trim() || form[field].length > max)
      errors[key] = `请填写${label}，最多 ${max} 字。`
  }
  if (form.location.length > 2000) errors.location_description = '位置说明最多 2000 字。'
  if (form.recapture.length > 2000) errors.recapture_requirements = '复拍要求最多 2000 字。'
  if (form.kind !== 'site' && (!parent || !allowedChildren[parent.kind].includes(form.kind)))
    errors.parent_id = '请先在目录中选择允许的所属对象。'
  if (!editing && parent && ['inactive', 'archived'].includes(parent.status))
    errors.parent_id = '所属对象已停用或归档，不能在其下新增档案。'
  return errors
}
function fields(form: AssetForm, parent: Asset | null) {
  return {
    name: form.name.trim(),
    location_description: form.location.trim() || null,
    recapture_requirements: form.recapture.trim() || null,
    source_reference: form.source.trim(),
    reason: form.reason.trim(),
    status: form.status,
    parent_id: parent?.asset_id ?? null,
    parent_version: parent?.version ?? null,
  }
}
export function createAssetPayload(form: AssetForm, parent: Asset | null): CreateAsset {
  return { ...fields(form, parent), code: form.code.trim(), kind: form.kind }
}
export function reviseAssetPayload(
  form: AssetForm,
  parent: Asset | null,
  version: string,
): ReviseAsset {
  return { ...fields(form, parent), expected_version: version }
}
