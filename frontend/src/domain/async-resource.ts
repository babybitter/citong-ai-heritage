import { shallowReactive } from 'vue'
import { ApiFailure } from '../services/transport.ts'

export type LoadState = 'idle' | 'loading' | 'ready' | 'empty' | 'stale' | 'failed' | 'denied'
export function createLatestResource<T>() {
  const state = shallowReactive<{
    status: LoadState
    data: T | null
    error: unknown
    pending: boolean
  }>({ status: 'idle', data: null, error: null, pending: false })
  let revision = 0
  let disposed = false
  let active: AbortController | null = null
  function cancel(clear = false) {
    revision++
    active?.abort()
    active = null
    state.pending = false
    if (clear) {
      state.data = null
      state.error = null
    }
    state.status = state.data === null ? 'idle' : 'stale'
  }
  async function load(
    loader: (signal: AbortSignal) => Promise<T>,
    empty: (value: T) => boolean = () => false,
  ) {
    if (disposed) return false
    cancel()
    const own = revision
    active = new AbortController()
    const signal = active.signal
    state.pending = true
    state.status = state.data === null ? 'loading' : 'stale'
    state.error = null
    try {
      const data = await loader(signal)
      if (own !== revision || disposed || signal.aborted) return false
      state.data = data
      state.status = empty(data) ? 'empty' : 'ready'
      return true
    } catch (error) {
      if (own !== revision || disposed || signal.aborted) return false
      state.error = error
      const denied = error instanceof ApiFailure && [401, 403, 404].includes(error.status)
      if (denied) state.data = null
      state.status = denied ? 'denied' : state.data === null ? 'failed' : 'stale'
      return false
    } finally {
      if (own === revision && !disposed) {
        state.pending = false
        active = null
      }
    }
  }
  return {
    state,
    load,
    cancel,
    dispose() {
      cancel(true)
      disposed = true
    },
  }
}

export interface CursorPage<T> {
  items: T[]
  next_cursor: string | null
  evaluated_at: string
}
/** Adapter must runtime-validate each page. Cursor is opaque, never a page number or total. */
export function createCursorPager<T>(
  fetchPage: (scope: string, cursor: string | null, signal: AbortSignal) => Promise<CursorPage<T>>,
  key: (item: T) => string,
  maxPages = 100,
) {
  if (!Number.isInteger(maxPages) || maxPages < 1 || maxPages > 1000)
    throw new Error('Invalid page bound')
  const resource = createLatestResource<CursorPage<T>>()
  let scope = ''
  let generation = 0
  let seen = new Set<string>()
  let pageCount = 0
  let running: Promise<boolean> | null = null
  const next = () => {
    if (running) return running
    if (!scope) return Promise.resolve(false)
    const current = resource.state.data
    if (current && current.next_cursor === null) return Promise.resolve(false)
    const cursor = current?.next_cursor ?? null
    const own = generation
    const requestedScope = scope
    let candidateCursor: string | null = null
    running = resource
      .load(
        async (signal) => {
          if (pageCount >= maxPages) throw new ApiFailure(0, 'invalid-response')
          const page = await fetchPage(requestedScope, cursor, signal)
          if (
            page.next_cursor !== null &&
            (!page.next_cursor ||
              page.next_cursor.length > 256 ||
              page.next_cursor === cursor ||
              seen.has(page.next_cursor))
          )
            throw new ApiFailure(0, 'invalid-response')
          const items = [...(current?.items ?? []), ...page.items]
          if (new Set(items.map(key)).size !== items.length)
            throw new ApiFailure(0, 'invalid-response')
          candidateCursor = page.next_cursor
          return { ...page, items }
        },
        (page) => page.items.length === 0,
      )
      .then((accepted) => {
        if (own === generation) {
          if (accepted) {
            pageCount++
            if (candidateCursor) seen.add(candidateCursor)
          }
          running = null
        }
        return accepted
      })
    return running
  }
  return {
    state: resource.state,
    next,
    reset(nextScope: string) {
      generation++
      resource.cancel(true)
      running = null
      seen = new Set()
      pageCount = 0
      scope = nextScope
    },
    dispose() {
      generation++
      running = null
      scope = ''
      resource.dispose()
    },
  }
}
