import { shallowReactive } from 'vue'

export function createConditionPreviews(
  urls = {
    create: (blob: Blob) => URL.createObjectURL(blob),
    revoke: (url: string) => URL.revokeObjectURL(url),
  },
) {
  const state = shallowReactive<
    Record<string, { url?: string; pending: boolean; error?: unknown }>
  >({})
  let scope = '',
    generation = 0
  const active = new Map<string, AbortController>()
  const timers = new Map<string, ReturnType<typeof setTimeout>>()
  function clear(nextScope = '') {
    generation++
    scope = nextScope
    for (const request of active.values()) request.abort()
    active.clear()
    for (const timer of timers.values()) clearTimeout(timer)
    timers.clear()
    for (const [key, item] of Object.entries(state)) {
      if (item.url) urls.revoke(item.url)
      delete state[key]
    }
  }
  async function load(
    expectedScope: string,
    key: string,
    loader: (signal: AbortSignal) => Promise<{ blob: Blob; expiresAt: number }>,
    restricted: (error: unknown) => void,
  ) {
    if (!scope || expectedScope !== scope || state[key]?.pending || state[key]?.url) return
    const own = generation,
      request = new AbortController()
    active.set(key, request)
    state[key] = { pending: true }
    try {
      const result = await loader(request.signal)
      if (generation !== own || request.signal.aborted || result.expiresAt <= Date.now()) return
      const url = urls.create(result.blob)
      state[key] = { pending: false, url }
      timers.set(
        key,
        setTimeout(
          () => {
            urls.revoke(url)
            timers.delete(key)
            if (generation === own) delete state[key]
          },
          Math.min(result.expiresAt - Date.now(), 120000),
        ),
      )
    } catch (error) {
      if (generation === own && !request.signal.aborted) {
        state[key] = { pending: false, error }
        restricted(error)
      }
    } finally {
      if (generation === own) {
        active.delete(key)
        if (state[key]?.pending) state[key] = { pending: false }
      }
    }
  }
  return { state, clear, load }
}
