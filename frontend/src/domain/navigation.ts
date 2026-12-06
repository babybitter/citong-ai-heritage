import { UUID, versionString } from '../services/api.ts'

export const implementedPages = [
  { key: 'home', name: 'project-home', label: '工作台' },
  { key: 'assets', name: 'project-assets', label: '古建档案' },
  { key: 'inspections', name: 'project-inspections', label: '我的巡检' },
  { key: 'followups', name: 'project-followups', label: '复查任务' },
  { key: 'knowledge', name: 'project-knowledge', label: '知识资料' },
  { key: 'sop', name: 'project-sop', label: 'SOP 模板' },
  { key: 'issues', name: 'project-conditions', label: '病害事项' },
  { key: 'reviews', name: 'project-reviews', label: '专家复核' },
  { key: 'reports', name: 'project-reports', label: '巡检报告' },
  { key: 'models', name: 'project-models', label: '模型版本' },
  { key: 'members', name: 'project-members', label: '项目成员' },
  { key: 'config', name: 'project-config', label: '项目配置' },
] as const
export function navigationFor(keys: readonly string[], current = 'home') {
  return implementedPages
    .filter((page) => keys.includes(page.key))
    .map((page) => ({ key: page.key, label: page.label, current: page.key === current }))
}
export function safeReturn(
  query: Record<string, unknown>,
): { name: string; params: Record<string, string> } | null {
  if (
    !implementedPages.some((page) => page.key === query.returnToKey) ||
    typeof query.projectId !== 'string' ||
    !UUID.test(query.projectId)
  )
    return null
  const params: Record<string, string> = { projectId: query.projectId.toLowerCase() }
  if (['members', 'config', 'models'].includes(String(query.returnToKey)))
    return { name: 'project-' + query.returnToKey, params }
  if (query.returnToKey === 'knowledge' && query.page === 'cases')
    return { name: 'project-cases', params }
  if (query.returnToKey === 'sop') {
    if (query.sopPane === 'instances') {
      if (query.templateId !== undefined || query.version !== undefined) return null
      if (query.instanceId !== undefined && query.instanceId !== '') {
        if (typeof query.instanceId !== 'string' || !UUID.test(query.instanceId)) return null
        params.instanceId = query.instanceId.toLowerCase()
      }
      return { name: 'sop-instances', params }
    }
    if (query.templateId === undefined && query.version === undefined)
      return { name: 'project-sop', params }
    if (typeof query.templateId !== 'string' || !UUID.test(query.templateId)) return null
    params.templateId = query.templateId.toLowerCase()
    if (query.version !== undefined) {
      try {
        params.version = versionString(query.version)
      } catch {
        return null
      }
    }
    return { name: params.version ? 'sop-version' : 'sop-detail', params }
  }
  if (query.returnToKey === 'knowledge') {
    if (
      query.documentId === undefined &&
      query.version === undefined &&
      query.ordinal === undefined
    )
      return { name: 'project-knowledge', params }
    if (typeof query.documentId !== 'string' || !UUID.test(query.documentId)) return null
    params.documentId = query.documentId.toLowerCase()
    try {
      params.version = versionString(query.version)
    } catch {
      return null
    }
    if (query.ordinal !== undefined) {
      if (
        typeof query.ordinal !== 'string' ||
        !/^\d{1,4}$/.test(query.ordinal) ||
        Number(query.ordinal) < 1 ||
        Number(query.ordinal) > 2000
      )
        return null
      params.ordinal = query.ordinal
    }
    return { name: params.ordinal ? 'knowledge-citation' : 'knowledge-version', params }
  }
  if (query.returnToKey === 'reports') {
    if (query.reportId !== undefined) {
      if (typeof query.reportId !== 'string' || !UUID.test(query.reportId)) return null
      params.reportId = query.reportId.toLowerCase()
    }
    if (query.version !== undefined) {
      if (!params.reportId) return null
      try {
        params.version = versionString(query.version)
      } catch {
        return null
      }
    }
    return {
      name: params.version
        ? 'report-version'
        : params.reportId
          ? 'report-detail'
          : 'project-reports',
      params,
    }
  }
  if (query.returnToKey === 'home') return { name: 'project-home', params }
  if (query.returnToKey === 'followups') {
    if (query.followupId !== undefined && query.conditionId !== undefined) return null
    for (const field of ['conditionId', 'followupId']) {
      const value = query[field]
      if (value !== undefined) {
        if (typeof value !== 'string' || !UUID.test(value)) return null
        params[field] = value.toLowerCase()
      }
    }
    if (query.version !== undefined) {
      if (!params.followupId) return null
      try {
        params.version = versionString(query.version)
      } catch {
        return null
      }
    }
    return {
      name: params.version
        ? 'followup-version'
        : params.followupId
          ? 'followup-detail'
          : params.conditionId
            ? 'condition-followups'
            : 'project-followups',
      params,
    }
  }
  if (query.returnToKey === 'reviews') {
    if (query.reviewId !== undefined) {
      if (typeof query.reviewId !== 'string' || !UUID.test(query.reviewId)) return null
      params.reviewId = query.reviewId.toLowerCase()
    }
    if (query.version !== undefined) {
      if (!params.reviewId) return null
      try {
        params.version = versionString(query.version)
      } catch {
        return null
      }
    }
    return {
      name: params.version
        ? 'review-version'
        : params.reviewId
          ? 'review-detail'
          : 'project-reviews',
      params,
    }
  }
  if (query.returnToKey === 'issues') {
    if (query.conditionId !== undefined && query.componentId !== undefined) return null
    for (const key of ['conditionId', 'componentId']) {
      if (query[key] !== undefined) {
        if (typeof query[key] !== 'string' || !UUID.test(query[key])) return null
        params[key] = query[key].toLowerCase()
      }
    }
    if (query.version !== undefined) {
      if (!params.conditionId) return null
      try {
        params.version = versionString(query.version)
      } catch {
        return null
      }
    }
    return {
      name: params.version
        ? 'condition-version'
        : params.conditionId
          ? 'condition-detail'
          : params.componentId
            ? 'component-conditions'
            : 'project-conditions',
      params,
    }
  }
  if (query.returnToKey === 'inspections') {
    if (query.inspectionId !== undefined) {
      if (typeof query.inspectionId !== 'string' || !UUID.test(query.inspectionId)) return null
      params.inspectionId = query.inspectionId.toLowerCase()
    }
    return { name: params.inspectionId ? 'inspection-detail' : 'project-inspections', params }
  }
  if (query.assetId !== undefined) {
    if (typeof query.assetId !== 'string' || !UUID.test(query.assetId)) return null
    params.assetId = query.assetId.toLowerCase()
  }
  if (query.version !== undefined) {
    if (!params.assetId) return null
    try {
      params.version = versionString(query.version)
    } catch {
      return null
    }
  }
  return {
    name: params.version ? 'asset-version' : params.assetId ? 'asset-detail' : 'project-assets',
    params,
  }
}
export function returnQuery(
  projectId: unknown,
  name: unknown = 'project-home',
  params: Record<string, unknown> = {},
): Record<string, string> {
  if (typeof projectId === 'string' && UUID.test(projectId)) {
    if (name === 'project-cases') return { returnToKey: 'knowledge', page: 'cases', projectId }
    for (const key of ['members', 'config', 'models'])
      if (name === 'project-' + key) return { returnToKey: key, projectId }
  }
  if (name === 'sop-instances') {
    const target = safeReturn({
      returnToKey: 'sop',
      sopPane: 'instances',
      projectId,
      instanceId: params.instanceId,
    })
    return target ? { returnToKey: 'sop', sopPane: 'instances', ...target.params } : {}
  }
  if (['project-sop', 'sop-detail', 'sop-version'].includes(name as string)) {
    const target = safeReturn({
      returnToKey: 'sop',
      projectId,
      templateId: params.templateId,
      version: params.version,
    })
    return target ? { returnToKey: 'sop', ...target.params } : {}
  }
  if (['project-knowledge', 'knowledge-version', 'knowledge-citation'].includes(name as string)) {
    const target = safeReturn({
      returnToKey: 'knowledge',
      projectId,
      documentId: params.documentId,
      version: params.version,
      ordinal: params.ordinal,
    })
    return target ? { returnToKey: 'knowledge', ...target.params } : {}
  }
  if (['project-reports', 'report-detail', 'report-version'].includes(name as string)) {
    const target = safeReturn({
      returnToKey: 'reports',
      projectId,
      reportId: params.reportId,
      version: params.version,
    })
    return target ? { returnToKey: 'reports', ...target.params } : {}
  }
  if (
    ['condition-followups', 'followup-detail', 'followup-version', 'project-followups'].includes(
      name as string,
    )
  ) {
    const target = safeReturn({
      returnToKey: 'followups',
      projectId,
      followupId: params.followupId,
      conditionId: params.conditionId,
      version: params.version,
    })
    return target ? { returnToKey: 'followups', ...target.params } : {}
  }
  const query = {
    returnToKey: ['project-reviews', 'review-detail', 'review-version'].includes(name as string)
      ? 'reviews'
      : ['project-assets', 'asset-detail', 'asset-version'].includes(name as string)
        ? 'assets'
        : ['project-inspections', 'inspection-detail'].includes(name as string)
          ? 'inspections'
          : [
                'project-conditions',
                'component-conditions',
                'condition-detail',
                'condition-version',
              ].includes(name as string)
            ? 'issues'
            : 'home',
    projectId,
    ...(['asset-detail', 'asset-version'].includes(name as string)
      ? { assetId: params.assetId }
      : {}),
    ...(['asset-version', 'condition-version', 'review-version'].includes(name as string)
      ? { version: params.version }
      : {}),
    ...(name === 'inspection-detail' ? { inspectionId: params.inspectionId } : {}),
    ...(['review-detail', 'review-version'].includes(name as string)
      ? { reviewId: params.reviewId }
      : {}),
    ...(name === 'component-conditions' ? { componentId: params.componentId } : {}),
    ...(['condition-detail', 'condition-version'].includes(name as string)
      ? { conditionId: params.conditionId }
      : {}),
  }
  const safe = safeReturn(query)
  return safe ? { returnToKey: query.returnToKey, ...safe.params } : {}
}
