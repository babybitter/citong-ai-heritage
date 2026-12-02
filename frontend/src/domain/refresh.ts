import { UUID } from '../services/api.ts'
import { returnQuery, safeReturn } from './navigation.ts'
import type { createWorkspace } from '../state/workspace.ts'

type Route = { name: unknown; params: Record<string, unknown>; query: Record<string, unknown> }
type Target = {
  name: string
  params?: Record<string, string>
  query?: Record<string, string | undefined>
}

/** Router-independent orchestration so navigation/revalidation races can be exercised. */
export function createWorkspaceRefresh(options: {
  workspace: ReturnType<typeof createWorkspace>
  getRoute: () => Route
  getRevision: () => number
  isNavigating: () => boolean
  replace: (target: Target) => Promise<unknown>
}) {
  return async function refreshWorkspace() {
    if (options.isNavigating() || options.workspace.state.revalidating) return
    const route = options.getRoute()
    const revision = options.getRevision()
    const current = () => revision === options.getRevision() && route === options.getRoute()
    const { workspace } = options
    const status = () => workspace.state.sessionState
    const id = route.params.projectId
    const projectId = typeof id === 'string' && UUID.test(id) ? id.toLowerCase() : null
    const background = status() === 'authenticated'
    if (background) await workspace.revalidate(projectId)
    else await workspace.checkSession()
    if (!current()) return
    if (status() === 'anonymous') {
      await options.replace({ name: 'login', query: returnQuery(id) })
      return
    }
    if (status() !== 'authenticated') return
    if (route.name === 'login') {
      await options.replace(safeReturn(route.query) || { name: 'workspace' })
      return
    }
    if (!background) {
      const loaded = await workspace.loadProjects()
      if (!current()) return
      if (!loaded) {
        if (status() === 'anonymous')
          await options.replace({ name: 'login', query: returnQuery(id) })
        return
      }
      if (projectId) await workspace.selectProject(projectId)
      if (!current()) return
    }
    if (status() === 'anonymous') await options.replace({ name: 'login', query: returnQuery(id) })
    else if (!projectId && workspace.state.projects.length)
      await options.replace({
        name: 'project-home',
        params: { projectId: workspace.state.projects[0]!.id },
      })
  }
}
