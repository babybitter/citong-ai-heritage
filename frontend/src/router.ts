import { createRouter, createWebHistory } from 'vue-router'
import { workspace } from './state/workspace.ts'
import { returnQuery, safeReturn } from './domain/navigation.ts'
import { UUID, versionString } from './services/api.ts'
import { allowWorkspaceNavigation } from './domain/navigation-guard.ts'
import { createWorkspaceRefresh } from './domain/refresh.ts'
import HomeView from './views/HomeView.vue'
import LoginView from './views/LoginView.vue'
import NotFoundView from './views/NotFoundView.vue'
import AssetsView from './views/AssetsView.vue'
import InspectionsView from './views/InspectionsView.vue'
import ConditionsView from './views/ConditionsView.vue'
import ReviewsView from './views/ReviewsView.vue'
import SopTemplatesView from './views/SopTemplatesView.vue'
import SopInstancesView from './views/SopInstancesView.vue'
import FollowupsView from './views/FollowupsView.vue'
import KnowledgeView from './views/KnowledgeView.vue'
import ReportsView from './views/ReportsView.vue'
import AdministrationView from './views/AdministrationView.vue'
import CaseLibraryView from './views/CaseLibraryView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    ...['members', 'config', 'models'].map((key) => ({
      path: `/projects/:projectId/${key}`,
      name: `project-${key}`,
      component: AdministrationView,
      meta: { requiresAuth: true },
    })),
    {
      path: '/projects/:projectId/cases',
      name: 'project-cases',
      component: CaseLibraryView,
      meta: { requiresAuth: true },
    },
    {
      path: '/projects/:projectId/sop/instances/:instanceId?',
      name: 'sop-instances',
      component: SopInstancesView,
      meta: { requiresAuth: true },
    },
    ...[
      { path: '/projects/:projectId/sop', name: 'project-sop' },
      { path: '/projects/:projectId/sop/:templateId', name: 'sop-detail' },
      { path: '/projects/:projectId/sop/:templateId/versions/:version', name: 'sop-version' },
    ].map((route) => ({ ...route, component: SopTemplatesView, meta: { requiresAuth: true } })),
    ...[
      { path: '/projects/:projectId/knowledge', name: 'project-knowledge' },
      {
        path: '/projects/:projectId/knowledge/:documentId/versions/:version',
        name: 'knowledge-version',
      },
      {
        path: '/projects/:projectId/knowledge/:documentId/versions/:version/fragments/:ordinal',
        name: 'knowledge-citation',
      },
    ].map((route) => ({ ...route, component: KnowledgeView, meta: { requiresAuth: true } })),
    ...[
      { path: '/projects/:projectId/reports', name: 'project-reports' },
      { path: '/projects/:projectId/reports/:reportId', name: 'report-detail' },
      { path: '/projects/:projectId/reports/:reportId/versions/:version', name: 'report-version' },
    ].map((route) => ({ ...route, component: ReportsView, meta: { requiresAuth: true } })),
    ...[
      { path: '/projects/:projectId/followups', name: 'project-followups' },
      { path: '/projects/:projectId/issues/:conditionId/followups', name: 'condition-followups' },
      { path: '/projects/:projectId/followups/:followupId', name: 'followup-detail' },
      {
        path: '/projects/:projectId/followups/:followupId/versions/:version',
        name: 'followup-version',
      },
    ].map((route) => ({ ...route, component: FollowupsView, meta: { requiresAuth: true } })),
    ...[
      { path: '/projects/:projectId/reviews', name: 'project-reviews' },
      { path: '/projects/:projectId/reviews/:reviewId', name: 'review-detail' },
      { path: '/projects/:projectId/reviews/:reviewId/versions/:version', name: 'review-version' },
    ].map((route) => ({ ...route, component: ReviewsView, meta: { requiresAuth: true } })),
    ...[
      { path: '/projects/:projectId/issues', name: 'project-conditions' },
      { path: '/projects/:projectId/issues/components/:componentId', name: 'component-conditions' },
      { path: '/projects/:projectId/issues/:conditionId', name: 'condition-detail' },
      {
        path: '/projects/:projectId/issues/:conditionId/versions/:version',
        name: 'condition-version',
      },
    ].map((route) => ({ ...route, component: ConditionsView, meta: { requiresAuth: true } })),
    { path: '/login', name: 'login', component: LoginView },
    { path: '/', name: 'workspace', component: HomeView, meta: { requiresAuth: true } },
    {
      path: '/projects/:projectId/home',
      name: 'project-home',
      component: HomeView,
      meta: { requiresAuth: true },
    },
    {
      path: '/projects/:projectId/assets',
      name: 'project-assets',
      component: AssetsView,
      meta: { requiresAuth: true },
    },
    {
      path: '/projects/:projectId/inspections',
      name: 'project-inspections',
      component: InspectionsView,
      meta: { requiresAuth: true },
    },
    {
      path: '/projects/:projectId/inspections/:inspectionId',
      name: 'inspection-detail',
      component: InspectionsView,
      meta: { requiresAuth: true },
    },
    {
      path: '/projects/:projectId/assets/:assetId',
      name: 'asset-detail',
      component: AssetsView,
      meta: { requiresAuth: true },
    },
    {
      path: '/projects/:projectId/assets/:assetId/versions/:version',
      name: 'asset-version',
      component: AssetsView,
      meta: { requiresAuth: true },
    },
    { path: '/:pathMatch(.*)*', name: 'not-found', component: NotFoundView },
  ],
  scrollBehavior() {
    return { top: 0 }
  },
})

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
  if (!allowWorkspaceNavigation()) return false
  navigationRevision++
  pendingRoute = to
  workspace.clearContext()
  if (to.name === 'not-found') return true
  await workspace.initialize()
  const { state } = workspace
  if (to.name === 'login') {
    const target = safeReturn(to.query)
    const safe = target ? returnQuery(target.params.projectId, target.name, target.params) : {}
    if (
      Object.keys(to.query).length !== Object.keys(safe).length ||
      Object.entries(safe).some(([key, value]) => to.query[key] !== value)
    )
      return { name: 'login', query: safe, replace: true }
    if (sessionStatus() === 'authenticated') return target || { name: 'workspace' }
    return true
  }
  if (sessionStatus() === 'anonymous')
    return {
      name: 'login',
      query: returnQuery(to.params.projectId, to.name, to.params),
      replace: true,
    }
  if (sessionStatus() !== 'authenticated') return true
  if (Object.keys(to.query).length || to.hash)
    return { name: to.name as string, params: to.params, replace: true }
  const id = to.params.projectId
  if (
    to.name === 'sop-instances' &&
    to.params.instanceId &&
    !UUID.test(String(to.params.instanceId))
  )
    return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
  if (
    ['sop-detail', 'sop-version'].includes(to.name as string) &&
    !safeReturn({ returnToKey: 'sop', ...to.params })
  )
    return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
  if (to.name !== 'workspace' && (typeof id !== 'string' || !UUID.test(id)))
    return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
  if (['asset-detail', 'asset-version'].includes(to.name as string)) {
    if (typeof to.params.assetId !== 'string' || !UUID.test(to.params.assetId))
      return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
    if (to.name === 'asset-version') {
      try {
        versionString(to.params.version)
      } catch {
        return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
      }
    }
  }
  if (
    ['report-detail', 'report-version'].includes(to.name as string) &&
    !safeReturn({ returnToKey: 'reports', ...to.params })
  )
    return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
  if (['review-detail', 'review-version'].includes(to.name as string)) {
    if (typeof to.params.reviewId !== 'string' || !UUID.test(to.params.reviewId))
      return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
    if (to.name === 'review-version') {
      try {
        versionString(to.params.version)
      } catch {
        return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
      }
    }
  }
  if (
    to.name === 'inspection-detail' &&
    (typeof to.params.inspectionId !== 'string' || !UUID.test(to.params.inspectionId))
  )
    return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
  if (
    ['followup-detail', 'followup-version', 'condition-followups'].includes(to.name as string) &&
    !safeReturn({ returnToKey: 'followups', ...to.params })
  ) {
    return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
  }
  if (
    ['condition-detail', 'condition-version', 'component-conditions'].includes(to.name as string)
  ) {
    const parameter =
      to.name === 'component-conditions' ? to.params.componentId : to.params.conditionId
    if (typeof parameter !== 'string' || !UUID.test(parameter))
      return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
    if (to.name === 'condition-version') {
      try {
        versionString(to.params.version)
      } catch {
        return { name: 'not-found', params: { pathMatch: ['unavailable'] }, replace: true }
      }
    }
  }
  const loaded = await workspace.loadProjects()
  if (sessionStatus() === 'anonymous')
    return { name: 'login', query: returnQuery(id, to.name, to.params), replace: true }
  if (!loaded) return true
  if (to.name === 'workspace') {
    if (state.projects.length)
      return { name: 'project-home', params: { projectId: state.projects[0]!.id }, replace: true }
    return true
  }
  await workspace.selectProject((id as string).toLowerCase())
  if (sessionStatus() === 'anonymous')
    return { name: 'login', query: returnQuery(id, to.name, to.params), replace: true }
  return true
})

export const refreshWorkspace = createWorkspaceRefresh({
  workspace,
  getRoute: () => router.currentRoute.value,
  getRevision: () => navigationRevision,
  isNavigating: () => !!pendingRoute,
  replace: (target) => router.replace(target),
})
