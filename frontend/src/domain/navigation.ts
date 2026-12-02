import { UUID } from '../services/api.ts'

/** T018 keys. Only actually implemented pages are registered here. */
export const implementedPages = [{ key: 'home', name: 'project-home', label: '工作台' }] as const
export function navigationFor(keys: readonly string[], current = 'home') {
  return implementedPages
    .filter((page) => keys.includes(page.key))
    .map((page) => ({ key: page.key, label: page.label, current: page.key === current }))
}
export function safeReturn(
  query: Record<string, unknown>,
): { name: 'project-home'; params: { projectId: string } } | null {
  if (
    query.returnToKey !== 'home' ||
    typeof query.projectId !== 'string' ||
    !UUID.test(query.projectId)
  )
    return null
  return { name: 'project-home', params: { projectId: query.projectId.toLowerCase() } }
}
export function returnQuery(projectId: unknown) {
  return typeof projectId === 'string' && UUID.test(projectId)
    ? { returnToKey: 'home', projectId: projectId.toLowerCase() }
    : {}
}
