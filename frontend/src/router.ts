import { createRouter, createWebHistory } from 'vue-router'
import { workspace } from './state/workspace.ts'
import { returnQuery, safeReturn } from './domain/navigation.ts'
import { UUID } from './services/api.ts'
import { createWorkspaceRefresh } from './domain/refresh.ts'
import HomeView from './views/HomeView.vue'
import LoginView from './views/LoginView.vue'
import NotFoundView from './views/NotFoundView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: LoginView },
    { path: '/', name: 'workspace', component: HomeView, meta: { requiresAuth: true } },
    {
      path: '/projects/:projectId/home',
      name: 'project-home',
      component: HomeView,
      meta: { requiresAuth: true },
    },
    { path: '/:pathMatch(.*)*', name: 'not-found', component: NotFoundView },
  ],
  scrollBehavior() {
    return { top: 0 }
  },
})

// Re-read after awaits: session state can be invalidated by concurrent API requests.
function sessionStatus() {
  return workspace.state.sessionState
}

let navigationRevision = 0
let pendingRoute: unknown
router.afterEach((to) => {
  if (pendingRoute === to) pendingRoute = undefined
})
router.onError(() => {
  pendingRoute = undefined
})
router.beforeEach(async (to) => {
  navigationRevision++
  pendingRoute = to
  workspace.clearContext()
  if (to.name === 'not-found') return true
  await workspace.initialize()
  const { state } = workspace
  if (to.name === 'login') {
    const target = safeReturn(to.query)
    const safe = target ? returnQuery(target.params.projectId) : {}
    if (
      Object.keys(to.query).length !== Object.keys(safe).length ||
      Object.entries(safe).some(([key, value]) => to.query[key] !== value)
    )
      return { name: 'login', query: safe, replace: true }
    if (sessionStatus() === 'authenticated') return target || { name: 'workspace' }
    return true
  }
  if (sessionStatus() === 'anonymous')
    return { name: 'login', query: returnQuery(to.params.projectId), replace: true }
  if (sessionStatus() !== 'authenticated') return true
  if (Object.keys(to.query).length || to.hash)
    return { name: to.name as string, params: to.params, replace: true }
  const id = to.params.projectId
  if (to.name === 'project-home' && (typeof id !== 'string' || !UUID.test(id)))
    return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
  const loaded = await workspace.loadProjects()
  if (sessionStatus() === 'anonymous')
    return { name: 'login', query: returnQuery(id), replace: true }
  if (!loaded) return true
  if (to.name === 'workspace') {
    if (state.projects.length)
      return { name: 'project-home', params: { projectId: state.projects[0]!.id }, replace: true }
    return true
  }
  await workspace.selectProject((id as string).toLowerCase())
  if (sessionStatus() === 'anonymous')
    return { name: 'login', query: returnQuery(id), replace: true }
  return true
})

/** Explicit retry/focus revalidation does not rely on navigating to an identical route. */
export const refreshWorkspace = createWorkspaceRefresh({
  workspace,
  getRoute: () => router.currentRoute.value,
  getRevision: () => navigationRevision,
  isNavigating: () => !!pendingRoute,
  replace: (target) => router.replace(target),
})
