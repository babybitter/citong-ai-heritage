import { shallowReactive } from 'vue'
import { ApiFailure } from '../services/transport.ts'

export interface SubmitIntent {
  readonly scope: string
  readonly key: string
  readonly body: string
}
type SubmitStatus =
  'idle' | 'ready' | 'submitting' | 'succeeded' | 'uncertain' | 'conflict' | 'failed'
function snapshot(value: unknown): string {
  let nodes = 0
  function clean(item: unknown, depth: number): unknown {
    if (++nodes > 10000 || depth > 32) throw new Error('Intent too complex')
    if (item === null || typeof item === 'string' || typeof item === 'boolean') return item
    if (typeof item === 'number' && Number.isFinite(item)) return item
    if (Array.isArray(item)) return item.map((v) => clean(v, depth + 1))
    if (typeof item === 'object' && Object.getPrototypeOf(item) === Object.prototype)
      return Object.fromEntries(
        Object.entries(item)
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([k, v]) => [k, clean(v, depth + 1)]),
      )
    throw new Error('Intent must be finite JSON')
  }
  const result = JSON.stringify(clean(value, 0))
  if (new TextEncoder().encode(result).length > 16384) throw new Error('Intent too large')
  return result
}
/** In-memory intent lock only. A server adapter must implement T037 authorization and idempotency. */
export function createSubmitController<T>(newKey: () => string = () => crypto.randomUUID()) {
  const state = shallowReactive<{
    status: SubmitStatus
    intent: SubmitIntent | null
    result: T | null
    error: unknown
  }>({ status: 'idle', intent: null, result: null, error: null })
  let active: AbortController | null = null
  let running: Promise<T> | null = null
  let revision = 0
  let disposed = false
  function prepare(scope: string, payload: unknown) {
    if (disposed || !scope || scope.length > 256) throw new Error('Invalid scope')
    const body = snapshot(payload)
    if (state.intent?.scope === scope && state.intent.body === body) return state.intent
    if (running || ['uncertain', 'conflict'].includes(state.status))
      throw new Error('Reconcile previous intent before replacing')
    const key = newKey()
    if (!/^[A-Za-z0-9_-]{16,128}$/.test(key)) throw new Error('Invalid intent key')
    state.intent = Object.freeze({ scope, key, body })
    state.status = 'ready'
    state.result = null
    state.error = null
    return state.intent
  }
  function submit(sender: (intent: SubmitIntent, signal: AbortSignal) => Promise<T>): Promise<T> {
    if (running) return running
    if (disposed || !state.intent || state.status === 'conflict')
      return Promise.reject(new Error('Prepare or reconcile intent first'))
    if (state.status === 'succeeded') return Promise.resolve(state.result as T)
    const intent = state.intent
    const own = revision
    active = new AbortController()
    const signal = active.signal
    state.status = 'submitting'
    state.error = null
    running = Promise.resolve()
      .then(() => {
        signal.throwIfAborted()
        return sender(intent, signal)
      })
      .then(
        (result) => {
          if (own === revision && !disposed && !signal.aborted) {
            state.result = result
            state.status = 'succeeded'
          }
          return result
        },
        (error: unknown) => {
          if (own === revision && !disposed) {
            state.error = error
            state.status =
              error instanceof ApiFailure && error.status === 409
                ? 'conflict'
                : signal.aborted ||
                    !(error instanceof ApiFailure) ||
                    error.status === 0 ||
                    error.status >= 500
                  ? 'uncertain'
                  : 'failed'
          }
          throw error
        },
      )
      .finally(() => {
        if (own === revision) {
          running = null
          active = null
        }
      })
    return running
  }
  return {
    state,
    prepare,
    submit,
    cancelRead() {
      if (active) {
        active.abort()
        state.status = 'uncertain'
      }
    },
    /** Caller must query current server result and get explicit new-intent confirmation first. */
    resetAfterReconcile() {
      if (running) throw new Error('Request still pending')
      revision++
      state.intent = null
      state.result = null
      state.error = null
      state.status = 'idle'
    },
    dispose() {
      disposed = true
      revision++
      active?.abort()
      active = null
      running = null
      state.result = null
      state.error = null
      state.intent = null
      state.status = 'idle'
    },
  }
}
