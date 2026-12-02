import { reactive } from 'vue'
import { api, ApiFailure } from '../services/api.ts'
import { failureFeedback } from '../services/transport.ts'
import type { Account, ApiPort, Capabilities, Credentials, Project } from '../services/contracts.ts'
import { navigationFor } from '../domain/navigation.ts'

export type SessionState =
  'checking' | 'anonymous' | 'authenticated' | 'unavailable' | 'logging-out' | 'logout-unconfirmed'
export type ContextState = 'loading' | 'ready' | 'empty' | 'failed' | 'denied' | 'unavailable'
export type LoginFailure =
  'invalid-credentials' | 'rate-limited' | 'unavailable' | 'network' | 'validation'

export function createWorkspace(client: ApiPort) {
  const state = reactive({
    sessionState: 'checking' as SessionState,
    account: null as Account | null,
    csrf: '',
    projects: [] as Project[],
    capabilities: null as Capabilities | null,
    context: 'loading' as ContextState,
    pendingProjectId: '',
    notice: '',
    loginPending: false,
    loginFailure: undefined as LoginFailure | undefined,
    loginFeedback: null as ReturnType<typeof failureFeedback> | null,
    loginErrorFields: [] as ('login_handle' | 'password')[],
    revalidating: false,
  })
  let sessionGeneration = 0
  let projectGeneration = 0
  let sessionRequest: AbortController | undefined
  let projectRequest: AbortController | undefined
  let initialization: Promise<void> | undefined
  let sessionCheck: Promise<void> | undefined
  let logoutCsrf = ''
  function clearProjects() {
    projectGeneration++
    projectRequest?.abort()
    state.projects = []
    state.capabilities = null
    state.context = 'loading'
    state.pendingProjectId = ''
    state.revalidating = false
  }
  function invalidateSession(notice = '登录状态已失效，请重新登录。') {
    sessionGeneration++
    sessionRequest?.abort()
    clearProjects()
    state.account = null
    state.csrf = ''
    state.sessionState = 'anonymous'
    state.notice = notice
  }
  function clearContext() {
    projectGeneration++
    projectRequest?.abort()
    state.capabilities = null
    state.context = 'loading'
    state.pendingProjectId = ''
    state.revalidating = false
  }
  async function performSessionCheck() {
    const generation = ++sessionGeneration
    sessionRequest?.abort()
    sessionRequest = new AbortController()
    clearProjects()
    state.account = null
    state.csrf = ''
    state.sessionState = 'checking'
    try {
      const session = await client.session(sessionRequest.signal)
      if (generation !== sessionGeneration) return
      state.account = session.account
      state.csrf = session.csrf_token
      state.sessionState = 'authenticated'
    } catch (error) {
      if (generation !== sessionGeneration) return
      if (error instanceof ApiFailure && error.status === 401) invalidateSession('请登录后继续。')
      else state.sessionState = 'unavailable'
    }
  }
  function checkSession() {
    if (!sessionCheck)
      sessionCheck = performSessionCheck().finally(() => {
        sessionCheck = undefined
      })
    return sessionCheck
  }
  async function initialize() {
    if (!initialization) initialization = checkSession()
    // A navigation that starts during focus revalidation waits for that identity check.
    await (sessionCheck || initialization)
  }
  async function login(credentials: Credentials) {
    if (state.loginPending) return false
    const generation = ++sessionGeneration
    sessionRequest?.abort()
    sessionRequest = new AbortController()
    clearProjects()
    state.account = null
    state.csrf = ''
    state.loginPending = true
    state.loginFailure = undefined
    state.loginFeedback = null
    state.loginErrorFields = []
    try {
      await client.login(credentials, sessionRequest.signal)
      const session = await client.session(sessionRequest.signal)
      if (generation !== sessionGeneration) return false
      state.account = session.account
      state.csrf = session.csrf_token
      state.sessionState = 'authenticated'
      state.notice = ''
      return true
    } catch (error) {
      if (generation !== sessionGeneration) return false
      const failure = error instanceof ApiFailure ? error : new ApiFailure(0, 'network')
      state.loginFeedback = failureFeedback(failure)
      state.loginErrorFields = failure.fields.filter(
        (field) => field === 'login_handle' || field === 'password',
      )
      state.loginFailure =
        failure.status === 401
          ? 'invalid-credentials'
          : failure.status === 429
            ? 'rate-limited'
            : failure.status === 422
              ? 'validation'
              : failure.kind === 'network'
                ? 'network'
                : 'unavailable'
      state.sessionState = 'anonymous'
      return false
    } finally {
      if (generation === sessionGeneration) state.loginPending = false
    }
  }
  async function loadProjects() {
    const generation = ++projectGeneration
    projectRequest?.abort()
    projectRequest = new AbortController()
    state.capabilities = null
    state.projects = []
    state.context = 'loading'
    try {
      let cursor: string | null = null
      const seen = new Set<string>()
      const projects = new Map<string, Project>()
      do {
        const page = await client.projects(cursor, projectRequest.signal)
        if (generation !== projectGeneration) return false
        for (const project of page.items) projects.set(project.id, project)
        cursor = page.next_cursor
        if (cursor && (seen.has(cursor) || seen.size >= 100))
          throw new ApiFailure(0, 'invalid-response')
        if (cursor) seen.add(cursor)
      } while (cursor)
      state.projects = [...projects.values()]
      if (!state.projects.length) state.context = 'empty'
      return true
    } catch (error) {
      if (generation !== projectGeneration) return false
      if (error instanceof ApiFailure && error.status === 401) invalidateSession()
      else state.context = 'failed'
      return false
    }
  }
  async function selectProject(projectId: string) {
    const generation = ++projectGeneration
    projectRequest?.abort()
    projectRequest = new AbortController()
    state.capabilities = null
    state.context = 'loading'
    state.pendingProjectId = projectId
    try {
      const capabilities = await client.capabilities(projectId, projectRequest.signal)
      if (generation !== projectGeneration) return false
      if (capabilities.project.id !== projectId) throw new ApiFailure(0, 'invalid-response')
      state.capabilities = capabilities
      state.context = navigationFor(capabilities.navigation_keys).length ? 'ready' : 'unavailable'
      return true
    } catch (error) {
      if (generation !== projectGeneration) return false
      if (error instanceof ApiFailure && error.status === 401) invalidateSession()
      else if (error instanceof ApiFailure && [403, 404].includes(error.status)) {
        state.projects = state.projects.filter((project) => project.id !== projectId)
        state.context = 'denied'
      } else state.context = 'failed'
      return false
    } finally {
      if (generation === projectGeneration) state.pendingProjectId = ''
    }
  }
  /** Keep a known view mounted while checking; commit only a complete, current scope. */
  async function revalidate(projectId: string | null) {
    if (state.sessionState !== 'authenticated' || !state.account || state.revalidating) return false
    const expectedAccount = state.account
    const identityGeneration = ++sessionGeneration
    const scopeGeneration = ++projectGeneration
    sessionRequest?.abort()
    projectRequest?.abort()
    const controller = new AbortController()
    sessionRequest = controller
    projectRequest = controller
    const current = () =>
      identityGeneration === sessionGeneration && scopeGeneration === projectGeneration
    state.revalidating = true
    try {
      const session = await client.session(controller.signal)
      if (!current()) return false
      if (
        session.account.id !== expectedAccount.id ||
        session.account.actor_subject_id !== expectedAccount.actor_subject_id
      ) {
        invalidateSession('登录身份已变化，请重新确认登录。')
        return false
      }
      const projects = new Map<string, Project>()
      const seen = new Set<string>()
      let cursor: string | null = null
      do {
        const page = await client.projects(cursor, controller.signal)
        if (!current()) return false
        for (const project of page.items) projects.set(project.id, project)
        cursor = page.next_cursor
        if (cursor && (seen.has(cursor) || seen.size >= 100))
          throw new ApiFailure(0, 'invalid-response')
        if (cursor) seen.add(cursor)
      } while (cursor)
      let capabilities: Capabilities | null = null
      let context: ContextState = projects.size ? 'loading' : 'empty'
      if (projectId && projects.size) {
        try {
          capabilities = await client.capabilities(projectId, controller.signal)
          if (!current()) return false
          if (capabilities.project.id !== projectId) throw new ApiFailure(0, 'invalid-response')
          context = navigationFor(capabilities.navigation_keys).length ? 'ready' : 'unavailable'
        } catch (error) {
          if (!current()) return false
          if (error instanceof ApiFailure && [403, 404].includes(error.status)) {
            projects.delete(projectId)
            context = 'denied'
          } else throw error
        }
      }
      if (!current()) return false
      state.account = session.account
      state.csrf = session.csrf_token
      state.projects = [...projects.values()]
      state.capabilities = capabilities
      state.context = context
      return true
    } catch (error) {
      if (!current()) return false
      if (error instanceof ApiFailure && error.status === 401) invalidateSession()
      else {
        invalidateSession('暂时无法确认当前访问权限，请重新连接。')
        state.sessionState = 'unavailable'
      }
      return false
    } finally {
      if (current()) state.revalidating = false
    }
  }
  async function logout(retry = false) {
    if (state.sessionState === 'logging-out') return
    logoutCsrf = retry ? logoutCsrf : state.csrf
    invalidateSession('')
    state.sessionState = 'logging-out'
    try {
      if (retry) logoutCsrf = (await client.session()).csrf_token
      await client.logout(logoutCsrf)
      state.sessionState = 'anonymous'
      state.notice = '已退出工作空间。'
      logoutCsrf = ''
    } catch (error) {
      if (error instanceof ApiFailure && error.status === 401) {
        state.sessionState = 'anonymous'
        state.notice = '登录状态已失效，当前页面已退出。'
        logoutCsrf = ''
      } else {
        state.sessionState = 'logout-unconfirmed'
        state.notice = '当前页面已锁定，服务端退出尚未确认。请重试退出。'
      }
    }
  }
  function goToLogin() {
    logoutCsrf = ''
    invalidateSession('')
    state.loginFailure = undefined
    state.loginFeedback = null
    state.loginErrorFields = []
    state.loginPending = false
  }
  return {
    state,
    initialize,
    checkSession,
    login,
    loadProjects,
    selectProject,
    revalidate,
    clearContext,
    invalidateSession,
    logout,
    goToLogin,
  }
}
export const workspace = createWorkspace(api)
