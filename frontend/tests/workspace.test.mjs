import test from 'node:test'
import assert from 'node:assert/strict'
import { createWorkspace } from '../src/state/workspace.ts'
import {
  ApiFailure,
  parseCapabilities,
  parseProjectPage,
  parseSession,
} from '../src/services/api.ts'
import { navigationFor, returnQuery, safeReturn } from '../src/domain/navigation.ts'
import { createWorkspaceRefresh } from '../src/domain/refresh.ts'

const A = '10000000-0000-0000-0000-000000000001'
const B = '10000000-0000-0000-0000-000000000002'
const account = { id: A, actor_subject_id: B, display_name: 'SIM TEST' }
const session = { account, csrf_token: 'a'.repeat(43) }
const scope = (id, keys = ['home']) => ({
  project: { id, name: id === A ? 'SIM PROJECT A' : 'SIM PROJECT B' },
  authorization_version: '9007199254740993',
  policy_version: 'T005-v1',
  capability_policy_version: 'T036-test-contract',
  evaluated_at: '2026-12-02T00:00:00Z',
  navigation_keys: keys,
  allowed_project_actions: [],
  resource_action_evaluation: 'required',
})
function port(overrides = {}) {
  return {
    session: async () => session,
    login: async () => session,
    logout: async () => {},
    projects: async () => ({
      items: [scope(A).project, scope(B).project],
      next_cursor: null,
      evaluated_at: '2026-12-02T00:00:00Z',
    }),
    capabilities: async (id) => scope(id),
    ...overrides,
  }
}
function deferred() {
  let resolve, reject
  const promise = new Promise((ok, fail) => {
    resolve = ok
    reject = fail
  })
  return { promise, resolve, reject }
}

test('return path only admits the implemented key and a UUID; no URL or array redirects', () => {
  assert.deepEqual(safeReturn({ returnToKey: 'home', projectId: A }), {
    name: 'project-home',
    params: { projectId: A },
  })
  for (const value of [
    { returnTo: 'https://attacker.test', projectId: A },
    { returnToKey: 'https://attacker.test', projectId: A },
    { returnToKey: 'home', projectId: '//attacker.test' },
    { returnToKey: ['home'], projectId: A },
    { returnToKey: 'home', projectId: [A] },
    { returnToKey: 'assets', projectId: A },
    { returnToKey: 'home', projectId: A + '/../../' },
  ])
    assert.equal(safeReturn(value), null)
  assert.deepEqual(returnQuery(undefined), {})
})

test('navigation is the intersection of server keys and implemented T018 pages', () => {
  assert.deepEqual(
    navigationFor(['assets', 'knowledge', 'https://attacker.test', 'home', 'platform']).map(
      (item) => item.key,
    ),
    ['home'],
  )
  assert.deepEqual(navigationFor(['assets', 'reviews']), [])
})

test('runtime contracts reject mismatched scope and numeric authorization versions', () => {
  assert.equal(parseCapabilities(scope(A), A).authorization_version, '9007199254740993')
  assert.throws(() => parseCapabilities(scope(A), B), ApiFailure)
  assert.throws(() => parseCapabilities({ ...scope(A), authorization_version: 2 }, A), ApiFailure)
  assert.throws(
    () => parseCapabilities({ ...scope(A), resource_action_evaluation: 'skip' }, A),
    ApiFailure,
  )
  assert.throws(
    () => parseProjectPage({ items: [], next_cursor: 0, evaluated_at: 'today' }),
    ApiFailure,
  )
  assert.throws(() => parseSession({ account, csrf_token: 'invalid' }), ApiFailure)
})

test('initialization is shared; a service failure never becomes empty or authenticated', async () => {
  let calls = 0
  const workspace = createWorkspace(
    port({
      session: async () => {
        calls++
        throw new ApiFailure(503)
      },
    }),
  )
  await Promise.all([workspace.initialize(), workspace.initialize()])
  assert.equal(calls, 1)
  assert.equal(workspace.state.sessionState, 'unavailable')
  assert.equal(workspace.state.account, null)
})

test('wrong credentials stay anonymous and no password enters persistent application state', async () => {
  const secret = 'synthetic-test-password-input'
  const workspace = createWorkspace(
    port({
      login: async () => {
        throw new ApiFailure(401)
      },
    }),
  )
  assert.equal(await workspace.login({ login_handle: 'sim_user', password: secret }), false)
  assert.equal(workspace.state.sessionState, 'anonymous')
  assert.equal(workspace.state.loginFailure, 'invalid-credentials')
  assert.equal(workspace.state.loginPending, false)
  assert.equal(JSON.stringify(workspace.state).includes(secret), false)
})

test('navigation initialization waits for an in-flight focus revalidation and shares its request', async () => {
  const revalidation = deferred()
  let calls = 0
  const workspace = createWorkspace(
    port({ session: async () => (++calls === 1 ? session : revalidation.promise) }),
  )
  await workspace.initialize()
  const focus = workspace.checkSession()
  let navigationReady = false
  const navigation = workspace.initialize().then(() => {
    navigationReady = true
  })
  const secondFocus = workspace.checkSession()
  await Promise.resolve()
  assert.equal(navigationReady, false)
  assert.equal(calls, 2)
  revalidation.resolve(session)
  await Promise.all([focus, navigation, secondFocus])
  assert.equal(navigationReady, true)
  assert.equal(workspace.state.sessionState, 'authenticated')
})

test('no projects and failed project service have distinct states; pagination cannot loop', async () => {
  const empty = createWorkspace(
    port({ projects: async () => ({ items: [], next_cursor: null, evaluated_at: 'now' }) }),
  )
  await empty.initialize()
  await empty.loadProjects()
  assert.equal(empty.state.context, 'empty')
  const failed = createWorkspace(
    port({
      projects: async () => {
        throw new ApiFailure(503)
      },
    }),
  )
  await failed.initialize()
  await failed.loadProjects()
  assert.equal(failed.state.context, 'failed')
  const loop = createWorkspace(
    port({
      projects: async () => ({
        items: [scope(A).project],
        next_cursor: 'repeat',
        evaluated_at: 'now',
      }),
    }),
  )
  await loop.initialize()
  await loop.loadProjects()
  assert.equal(loop.state.context, 'failed')
  assert.deepEqual([...loop.state.projects], [])
})

test('switching projects immediately clears old context and discards late responses', async () => {
  const slowA = deferred(),
    fastB = deferred()
  const workspace = createWorkspace(
    port({ capabilities: (id) => (id === A ? slowA.promise : fastB.promise) }),
  )
  await workspace.initialize()
  await workspace.loadProjects()
  const first = workspace.selectProject(A)
  assert.equal(workspace.state.capabilities, null)
  const second = workspace.selectProject(B)
  fastB.resolve(scope(B))
  await second
  slowA.resolve(scope(A))
  await first
  assert.equal(workspace.state.capabilities.project.id, B)
  assert.equal(workspace.state.context, 'ready')
})

test('a late 401 from a cancelled project cannot log out the newly selected project', async () => {
  const slow = deferred()
  const workspace = createWorkspace(
    port({ capabilities: (id) => (id === A ? slow.promise : Promise.resolve(scope(B))) }),
  )
  await workspace.initialize()
  const first = workspace.selectProject(A)
  await workspace.selectProject(B)
  slow.reject(new ApiFailure(401))
  await first
  assert.equal(workspace.state.sessionState, 'authenticated')
  assert.equal(workspace.state.capabilities.project.id, B)
})

test('current 401 clears all identity, CSRF, project names and capabilities', async () => {
  const workspace = createWorkspace(
    port({
      capabilities: async () => {
        throw new ApiFailure(401)
      },
    }),
  )
  await workspace.initialize()
  await workspace.loadProjects()
  await workspace.selectProject(A)
  assert.equal(workspace.state.sessionState, 'anonymous')
  assert.equal(workspace.state.account, null)
  assert.equal(workspace.state.csrf, '')
  assert.deepEqual([...workspace.state.projects], [])
  assert.equal(workspace.state.capabilities, null)
})

test('403/404 removes the denied project and does not turn into a successful empty scope', async () => {
  const workspace = createWorkspace(
    port({
      capabilities: async () => {
        throw new ApiFailure(404)
      },
    }),
  )
  await workspace.initialize()
  await workspace.loadProjects()
  await workspace.selectProject(A)
  assert.equal(workspace.state.context, 'denied')
  assert.deepEqual(
    workspace.state.projects.map((item) => item.id),
    [B],
  )
  assert.equal(workspace.state.capabilities, null)
})

test('logout locks sensitive UI immediately; network failure never claims server revocation', async () => {
  const pending = deferred()
  let calls = 0
  const workspace = createWorkspace(
    port({
      logout: async () => {
        calls++
        return pending.promise
      },
    }),
  )
  await workspace.initialize()
  await workspace.loadProjects()
  await workspace.selectProject(A)
  const leaving = workspace.logout()
  assert.equal(workspace.state.sessionState, 'logging-out')
  assert.equal(workspace.state.account, null)
  assert.equal(workspace.state.capabilities, null)
  assert.equal(workspace.state.csrf, '')
  pending.reject(new ApiFailure(0, 'network'))
  await leaving
  assert.equal(workspace.state.sessionState, 'logout-unconfirmed')
  assert.equal(calls, 1)
})

test('delayed project response after logout cannot restore a private view', async () => {
  const pending = deferred()
  const workspace = createWorkspace(port({ capabilities: async () => pending.promise }))
  await workspace.initialize()
  await workspace.loadProjects()
  const selection = workspace.selectProject(A)
  await workspace.logout()
  pending.resolve(scope(A))
  await selection
  assert.equal(workspace.state.sessionState, 'anonymous')
  assert.equal(workspace.state.capabilities, null)
})

test('background identity and scope revalidation preserve the ready view until atomic commit', async () => {
  const pendingSession = deferred(),
    pendingScope = deferred()
  let rechecking = false
  const workspace = createWorkspace(
    port({
      session: () => (rechecking ? pendingSession.promise : Promise.resolve(session)),
      capabilities: (id) => (rechecking ? pendingScope.promise : Promise.resolve(scope(id))),
    }),
  )
  await workspace.initialize()
  await workspace.loadProjects()
  await workspace.selectProject(A)
  const visibleScope = workspace.state.capabilities
  rechecking = true
  const pending = workspace.revalidate(A)
  assert.equal(workspace.state.revalidating, true)
  assert.equal(workspace.state.sessionState, 'authenticated')
  assert.equal(workspace.state.context, 'ready')
  assert.equal(workspace.state.capabilities, visibleScope)
  pendingSession.resolve(session)
  await Promise.resolve()
  assert.equal(workspace.state.capabilities, visibleScope)
  pendingScope.resolve({ ...scope(A), authorization_version: '3' })
  await pending
  assert.equal(workspace.state.capabilities.authorization_version, '3')
  assert.equal(workspace.state.context, 'ready')
  assert.equal(workspace.state.revalidating, false)
})

test('background 401, changed identity and service failure clear private state', async () => {
  for (const mode of ['expired', 'changed', 'unavailable']) {
    let rechecking = false
    const workspace = createWorkspace(
      port({
        session: async () => {
          if (!rechecking) return session
          if (mode === 'changed') return { ...session, account: { ...account, id: B } }
          throw new ApiFailure(mode === 'expired' ? 401 : 503)
        },
      }),
    )
    await workspace.initialize()
    await workspace.loadProjects()
    await workspace.selectProject(A)
    rechecking = true
    await workspace.revalidate(A)
    assert.equal(workspace.state.sessionState, mode === 'unavailable' ? 'unavailable' : 'anonymous')
    assert.equal(workspace.state.account, null)
    assert.equal(workspace.state.csrf, '')
    assert.equal(workspace.state.capabilities, null)
    assert.deepEqual([...workspace.state.projects], [])
    assert.equal(workspace.state.revalidating, false)
  }
})

test('cancelled background checks cannot overwrite a newly selected project or its session', async () => {
  for (const expired of [false, true]) {
    const pending = deferred()
    let rechecking = false
    const workspace = createWorkspace(
      port({ session: () => (rechecking ? pending.promise : Promise.resolve(session)) }),
    )
    await workspace.initialize()
    await workspace.loadProjects()
    await workspace.selectProject(A)
    rechecking = true
    const refresh = workspace.revalidate(A)
    workspace.clearContext()
    await workspace.selectProject(B)
    if (expired) pending.reject(new ApiFailure(401))
    else pending.resolve(session)
    await refresh
    assert.equal(workspace.state.sessionState, 'authenticated')
    assert.equal(workspace.state.capabilities.project.id, B)
    assert.equal(workspace.state.revalidating, false)
  }
})

test('route refresh skips active navigation and never restores an outdated return target', async () => {
  const pending = deferred()
  let rechecking = false,
    navigating = true,
    revision = 0
  let route = { name: 'project-home', params: { projectId: A }, query: {} }
  const replacements = []
  const workspace = createWorkspace(
    port({ session: () => (rechecking ? pending.promise : Promise.resolve(session)) }),
  )
  await workspace.initialize()
  const refresh = createWorkspaceRefresh({
    workspace,
    getRoute: () => route,
    getRevision: () => revision,
    isNavigating: () => navigating,
    replace: async (target) => {
      replacements.push(target)
    },
  })
  await refresh()
  assert.equal(workspace.state.revalidating, false)
  navigating = false
  rechecking = true
  const checking = refresh()
  revision++
  route = { name: 'project-home', params: { projectId: B }, query: {} }
  workspace.clearContext()
  await workspace.selectProject(B)
  pending.reject(new ApiFailure(401))
  await checking
  assert.deepEqual(replacements, [])
  assert.equal(workspace.state.capabilities.project.id, B)
})

test('route refresh sends a current expired session to the fixed current project return target', async () => {
  let expired = false
  const workspace = createWorkspace(
    port({
      session: async () => {
        if (expired) throw new ApiFailure(401)
        return session
      },
    }),
  )
  await workspace.initialize()
  const route = { name: 'project-home', params: { projectId: A }, query: {} }
  const replacements = []
  const refresh = createWorkspaceRefresh({
    workspace,
    getRoute: () => route,
    getRevision: () => 0,
    isNavigating: () => false,
    replace: async (target) => {
      replacements.push(target)
    },
  })
  expired = true
  await refresh()
  assert.deepEqual(replacements, [{ name: 'login', query: { returnToKey: 'home', projectId: A } }])
})
