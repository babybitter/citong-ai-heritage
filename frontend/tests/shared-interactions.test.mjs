import test from 'node:test'
import assert from 'node:assert/strict'
import {
  createApi,
  parseSession,
  parseProjectPage,
  parseCapabilities,
  versionString,
  timestamp,
} from '../src/services/api.ts'
import { ApiFailure, createTransport, failureFeedback } from '../src/services/transport.ts'
import { createLatestResource, createCursorPager } from '../src/domain/async-resource.ts'
import { createSubmitController } from '../src/domain/submit-intent.ts'
import { createRunMonitor } from '../src/domain/run-monitor.ts'

const A = '10000000-0000-0000-0000-000000000001'
const B = '10000000-0000-0000-0000-000000000002'
const now = '2026-12-02T07:00:00Z'
const session = {
  account: { id: A, actor_subject_id: B, display_name: 'SIM' },
  csrf_token: 'a'.repeat(43),
}
const page = (items = [], cursor = null) => ({ items, next_cursor: cursor, evaluated_at: now })
const caps = {
  project: { id: A, name: 'SIM' },
  authorization_version: '9223372036854775807',
  policy_version: 'T005-v1',
  capability_policy_version: 'T036-v1',
  evaluated_at: now,
  navigation_keys: ['home'],
  allowed_project_actions: ['project.read'],
  resource_action_evaluation: 'required',
}
function deferred() {
  let resolve, reject
  const promise = new Promise((a, b) => {
    resolve = a
    reject = b
  })
  return { promise, resolve, reject }
}
const json = (body, status = 200, headers = {}) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  })

test('rejected non-JSON success and error streams are cancelled', async () => {
  for (const status of [200, 503]) {
    let cancelled = 0
    const body = new ReadableStream({
      cancel() {
        cancelled++
      },
    })
    await assert.rejects(
      createTransport(
        async () => new Response(body, { status, headers: { 'content-type': 'text/html' } }),
      )('/api/projects'),
    )
    assert.equal(cancelled, 1)
    assert.equal(body.locked, false)
  }
})
test('disposing an intent clears all scoped draft content, keys and result', async () => {
  const controller = createSubmitController(() => A)
  controller.prepare('private-project/record', { note: 'private draft' })
  await controller.submit(async () => 'private receipt')
  controller.dispose()
  assert.equal(controller.state.intent, null)
  assert.equal(controller.state.result, null)
  assert.equal(controller.state.error, null)
  assert.equal(JSON.stringify(controller.state).includes('private'), false)
  assert.throws(() => controller.prepare('other', {}))
})
test('a cancellation request is pending until the server returns cancelled', async () => {
  const monitor = createRunMonitor({
    read: async () => ({
      project_id: A,
      run_id: B,
      status: 'cancel_requested',
      progress: null,
      version: '3',
      evaluated_at: now,
    }),
  })
  monitor.select(A, B)
  await monitor.refresh()
  assert.equal(monitor.state.data.status, 'cancel_requested')
})

test('generated consumers distinguish session required expiry from successful login', async () => {
  assert.deepEqual(parseSession(session), session)
  assert.throws(() => parseSession(session, true), ApiFailure)
  const api = createApi(async () => session)
  await assert.rejects(api.session(), ApiFailure)
  assert.deepEqual(await api.login({ login_handle: 'SIM', password: 'test-only' }), session)
  assert.equal(
    parseSession({ ...session, absolute_expires_at: now }, true).absolute_expires_at,
    now,
  )
})
test('runtime limits reject imprecise versions, invalid calendar times and future capabilities', () => {
  for (const bad of [0, 1, 1.1, '01', '-1', '0', '9223372036854775808', '1e3', '１２'])
    assert.throws(() => versionString(bad))
  for (const good of ['1', '9007199254740993', '9223372036854775807'])
    assert.equal(versionString(good), good)
  for (const bad of [
    'today',
    '2026-02-30T00:00:00Z',
    '2026-12-01T24:00:00Z',
    '2026-12-01T00:00:00',
    '2026-12-01T00:00:00+24:00',
  ])
    assert.throws(() => timestamp(bad))
  assert.equal(timestamp('2024-02-29T23:59:59.123456+08:00'), '2024-02-29T23:59:59.123456+08:00')
  assert.deepEqual(parseCapabilities(caps, A), caps)
  for (const patch of [
    { navigation_keys: ['future.admin'] },
    { allowed_project_actions: ['asset.write'] },
    { authorization_version: '9223372036854775808' },
  ])
    assert.throws(() => parseCapabilities({ ...caps, ...patch }, A))
  assert.throws(() => parseProjectPage(page([], 'a'.repeat(257))))
  assert.throws(() =>
    parseProjectPage(
      page([
        { id: A, name: 'a' },
        { id: A, name: 'b' },
      ]),
    ),
  )
})
test('transport enforces same origin, no redirect, no retries and empty 204 response', async () => {
  const calls = []
  const request = createTransport(async (path, options) => {
    calls.push({ path, options })
    return new Response(null, { status: 204 })
  })
  assert.equal(
    await request('/api/auth/logout', {
      method: 'POST',
      credentials: 'include',
      redirect: 'follow',
    }),
    undefined,
  )
  assert.equal(calls.length, 1)
  assert.equal(calls[0].options.credentials, 'same-origin')
  assert.equal(calls[0].options.redirect, 'error')
  assert.equal(calls[0].options.cache, 'no-store')
  for (const path of [
    'https://elsewhere.test/api/',
    '//elsewhere.test/api/',
    '/api/../secret',
    '/api\\auth',
    '/api/%2e%2e',
  ])
    await assert.rejects(request(path))
  assert.equal(calls.length, 1)
})
test('errors use trusted catalog and allowlisted diagnostic metadata only', async () => {
  const request = createTransport(async () =>
    json(
      {
        request_id: A,
        error: {
          code: 'REQUEST_VALIDATION_FAILED',
          message: '<secret stack>',
          fields: ['password'],
        },
        detail: 'private input',
      },
      422,
      { 'X-Request-ID': A },
    ),
  )
  await assert.rejects(request('/api/auth/login'), (error) => {
    assert.deepEqual(error.fields, ['password'])
    assert.equal(error.requestId, A)
    assert.equal(failureFeedback(error).message.includes('<secret'), false)
    assert.equal(JSON.stringify(error).includes('private input'), false)
    return true
  })
  const invalid = createTransport(async () =>
    json(
      {
        request_id: A,
        error: { code: '__proto__', message: 'private', fields: ['private-field'] },
      },
      403,
      { 'X-Request-ID': B },
    ),
  )
  await assert.rejects(invalid('/api/projects'), (e) => {
    assert.equal(e.code, undefined)
    assert.equal(e.requestId, undefined)
    assert.deepEqual(e.fields, [])
    return true
  })
})
test('oversized, invalid MIME and nonfinite successful JSON never become valid data', async () => {
  for (const response of [
    new Response('<html>'),
    new Response('{"v":1e999}', { headers: { 'content-type': 'application/json' } }),
    json('x'.repeat(1048576)),
  ]) {
    await assert.rejects(
      createTransport(async () => response)('/api/projects'),
      (e) => e.kind === 'invalid-response',
    )
  }
  await assert.rejects(
    createTransport(
      async () =>
        new Response('x'.repeat(20000), {
          status: 503,
          headers: { 'content-type': 'application/json' },
        }),
    )('/api/projects'),
    (e) => e.status === 503 && !e.code,
  )
})
test('manual cancellation and network timeout stay distinct, including stalled response streams', async () => {
  const cancelled = new AbortController()
  cancelled.abort()
  let calls = 0
  await assert.rejects(
    createTransport(async () => {
      calls++
      return json({})
    })('/api/projects', { signal: cancelled.signal }),
    (e) => e.kind === 'cancelled',
  )
  assert.equal(calls, 0)
  const keepAlive = setTimeout(() => {}, 100)
  try {
    await assert.rejects(
      createTransport(
        async () =>
          new Response(new ReadableStream({ start() {} }), {
            headers: { 'content-type': 'application/json' },
          }),
        15,
      )('/api/projects'),
      (e) => e.kind === 'timeout',
    )
  } finally {
    clearTimeout(keepAlive)
  }
  let mutations = 0
  await assert.rejects(
    createTransport(async () => {
      mutations++
      throw new Error('private socket details')
    })('/api/auth/logout', { method: 'POST' }),
    (e) => e.kind === 'network' && e.message === 'network',
  )
  assert.equal(mutations, 1)
})
test('latest request ignores old success, old denial and disposed continuations', async () => {
  const resource = createLatestResource()
  const old = deferred()
  const first = resource.load(() => old.promise)
  await resource.load(async () => 'new project')
  old.reject(new ApiFailure(401))
  assert.equal(await first, false)
  assert.equal(resource.state.data, 'new project')
  const late = deferred()
  const pending = resource.load(() => late.promise)
  resource.dispose()
  late.resolve('private')
  await pending
  assert.equal(resource.state.data, null)
  assert.equal(await resource.load(async () => 'should not load'), false)
})
test('refresh failure retains explicitly stale data; current denial removes it', async () => {
  const resource = createLatestResource()
  await resource.load(async () => 'authorized record')
  await resource.load(async () => {
    throw new ApiFailure(503)
  })
  assert.equal(resource.state.status, 'stale')
  assert.equal(resource.state.data, 'authorized record')
  await resource.load(async () => {
    throw new ApiFailure(403)
  })
  assert.equal(resource.state.status, 'denied')
  assert.equal(resource.state.data, null)
})
test('pager deduplicates concurrent next, preserves opaque cursor and detects a loop', async () => {
  const calls = []
  const wait = deferred()
  const pager = createCursorPager(
    async (scope, cursor) => {
      calls.push([scope, cursor])
      if (!cursor) return wait.promise
      return page([{ id: B }], 'opaque#cursor')
    },
    (v) => v.id,
  )
  pager.reset('project/filter')
  const a = pager.next(),
    b = pager.next()
  assert.equal(a, b)
  wait.resolve(page([{ id: A }], 'opaque#cursor'))
  assert.equal(await a, true)
  assert.equal(await pager.next(), false)
  assert.equal(pager.state.status, 'stale')
  assert.equal(pager.state.data.items.length, 1)
  assert.deepEqual(calls, [
    ['project/filter', null],
    ['project/filter', 'opaque#cursor'],
  ])
})
test('pager reset discards previous filter response and distinguishes failed/empty', async () => {
  const old = deferred()
  const pager = createCursorPager(
    async (scope) =>
      scope === 'old'
        ? old.promise
        : scope === 'bad'
          ? Promise.reject(new ApiFailure(503))
          : page(),
    (v) => v.id,
  )
  pager.reset('old')
  const pending = pager.next()
  pager.reset('new')
  await pager.next()
  old.resolve(page([{ id: A }]))
  await pending
  assert.equal(pager.state.status, 'empty')
  assert.deepEqual(pager.state.data.items, [])
  pager.reset('bad')
  await pager.next()
  assert.equal(pager.state.status, 'failed')
  assert.equal(pager.state.data, null)
})
test('one immutable submit intent survives network ambiguity and suppresses duplicate success', async () => {
  const controller = createSubmitController(() => A)
  const body = { note: 'first', expectedVersion: '9007199254740993' }
  const intent = controller.prepare('project/record', body)
  body.note = 'changed'
  const wait = deferred()
  let calls = 0
  const send = async (current) => {
    calls++
    assert.equal(current, intent)
    return wait.promise
  }
  const first = controller.submit(send)
  const duplicate = controller.submit(send)
  assert.equal(first, duplicate)
  await Promise.resolve()
  assert.equal(calls, 1)
  assert.match(intent.body, /first/)
  wait.reject(new ApiFailure(0, 'network'))
  await assert.rejects(first)
  assert.equal(controller.state.status, 'uncertain')
  assert.throws(() => controller.prepare('another', {}))
  let retried
  assert.equal(
    await controller.submit(async (same) => {
      retried = same
      return 'receipt'
    }),
    'receipt',
  )
  assert.equal(retried.key, intent.key)
  assert.equal(retried.body, intent.body)
  assert.equal(
    await controller.submit(async () => {
      throw new Error('must not resend')
    }),
    'receipt',
  )
})
test('conflict preserves draft and requires explicit reconciliation; malformed JSON never creates intent', async () => {
  let counter = 0
  const controller = createSubmitController(() => (++counter).toString().padStart(16, 'a'))
  const original = controller.prepare('scope', { reason: 'retain me', version: '1' })
  await assert.rejects(
    controller.submit(async () => {
      throw new ApiFailure(409)
    }),
  )
  assert.equal(controller.state.status, 'conflict')
  assert.equal(controller.state.intent, original)
  await assert.rejects(controller.submit(async () => 'no retry'))
  assert.throws(() => controller.prepare('scope', { version: '2' }))
  controller.resetAfterReconcile()
  const next = controller.prepare('scope', { version: '2' })
  assert.notEqual(next.key, original.key)
  for (const bad of [{ v: NaN }, { v: undefined }, { v: 1n }, new Date()])
    assert.throws(() => createSubmitController().prepare('scope', bad))
})
test('cancelling a pending submit cannot label the backend cancelled or completed', async () => {
  const controller = createSubmitController(() => A)
  controller.prepare('scope', {})
  const wait = deferred()
  const pending = controller.submit(() => wait.promise)
  await Promise.resolve()
  controller.cancelRead()
  wait.resolve('late server reply')
  await pending
  assert.equal(controller.state.status, 'uncertain')
  assert.equal(controller.state.result, null)
})
test('a new run monitor queries the same IDs, unknown progress stays null and completion requires response', async () => {
  const calls = []
  const port = {
    read: async (project, run) => {
      calls.push([project, run])
      return {
        project_id: project,
        run_id: run,
        status: 'awaiting_human',
        progress: null,
        version: '1',
        evaluated_at: now,
      }
    },
  }
  const first = createRunMonitor(port)
  first.select(A, B)
  await first.refresh()
  first.dispose()
  const restored = createRunMonitor(port)
  restored.select(A, B)
  await restored.refresh()
  assert.deepEqual(calls, [
    [A, B],
    [A, B],
  ])
  assert.equal(restored.state.data.progress, null)
  assert.equal(restored.state.data.status, 'awaiting_human')
  restored.stopReading()
  assert.equal(restored.state.data.status, 'awaiting_human')
})
test('run identity mismatches and version regression fail, late run replies cannot cross scope', async () => {
  let result = {
    project_id: A,
    run_id: B,
    status: 'running',
    progress: null,
    version: '2',
    evaluated_at: now,
  }
  const monitor = createRunMonitor({ read: async () => result })
  monitor.select(A, B)
  await monitor.refresh()
  result = { ...result, version: '1' }
  assert.equal(await monitor.refresh(), false)
  assert.equal(monitor.state.data.version, '2')
  result = { ...result, project_id: B }
  monitor.select(A, B)
  assert.equal(await monitor.refresh(), false)
  assert.equal(monitor.state.data, null)
  const wait = deferred()
  const late = createRunMonitor({ read: async () => wait.promise })
  late.select(A, B)
  const pending = late.refresh()
  late.select(B, A)
  wait.resolve({ ...result, project_id: A, run_id: B })
  await pending
  assert.equal(late.state.data, null)
})
