import { createLatestResource } from './async-resource.ts'
import { ApiFailure } from '../services/transport.ts'
import type { Asset, AssetApi, AssetPage } from '../services/assets.ts'

export interface ArchiveScope {
  accountId: string
  actorId: string
  projectId: string
  authorizationVersion: string
}
export interface ArchiveBundle {
  roots: AssetPage
  selected: Asset | null
  ancestors: Asset[]
  children: AssetPage | null
  historical: boolean
  canMaintain: boolean
  seenRootCursors: string[]
  seenChildCursors: string[]
}
export function archiveScopeKey(scope: ArchiveScope) {
  return [scope.accountId, scope.actorId, scope.projectId, scope.authorizationVersion].join(':')
}
function mergePage(previous: AssetPage, page: AssetPage, history = false): AssetPage {
  const items = [...previous.items, ...page.items]
  if (new Set(items.map((item) => (history ? item.version : item.asset_id))).size !== items.length)
    throw new ApiFailure(0, 'invalid-response')
  if (
    history &&
    page.items.length &&
    previous.items.length &&
    BigInt(page.items[0]!.version) <= BigInt(previous.items.at(-1)!.version)
  )
    throw new ApiFailure(0, 'invalid-response')
  return { ...page, items }
}
export function createArchiveController(client: AssetApi, restricted: (error: ApiFailure) => void) {
  const resource = createLatestResource<ArchiveBundle>()
  const history = createLatestResource<AssetPage>()
  let scope: ArchiveScope | null = null
  let selectedId: string | undefined
  let selectedVersion: string | undefined
  let historyCursors = new Set<string>()
  let generation = 0
  let disposed = false
  function clear() {
    generation++
    scope = null
    selectedId = undefined
    selectedVersion = undefined
    historyCursors = new Set()
    resource.cancel(true)
    history.cancel(true)
  }
  function handle(error: unknown) {
    if (error instanceof ApiFailure && [401, 403, 404].includes(error.status)) {
      clear()
      resource.state.status = 'denied'
      resource.state.error = error
      restricted(error)
    }
  }
  async function open(nextScope: ArchiveScope, assetId?: string, version?: string) {
    clear()
    if (disposed) return false
    scope = { ...nextScope }
    selectedId = assetId
    selectedVersion = version
    const own = generation
    const projectId = scope.projectId
    const accepted = await resource.load(
      async (signal) => {
        const roots = await client.list(projectId, { kind: 'site' }, signal)
        let selected: Asset | null = null
        const ancestors: Asset[] = []
        let children: AssetPage | null = null
        if (assetId) {
          selected = await client.detail(projectId, assetId, version, signal)
          let current = selected
          const visited = new Set([selected.asset_id])
          while (current.parent_id) {
            if (ancestors.length >= 3 || visited.has(current.parent_id))
              throw new ApiFailure(0, 'invalid-response')
            const parent = await client.detail(
              projectId,
              current.parent_id,
              current.parent_version!,
              signal,
            )
            if (parent.kind !== current.parent_kind) throw new ApiFailure(0, 'invalid-response')
            ancestors.unshift(parent)
            visited.add(parent.asset_id)
            current = parent
          }
          if (!version && selected.kind !== 'point')
            children = await client.list(projectId, { parentId: selected.asset_id }, signal)
        }
        return {
          roots,
          selected,
          ancestors,
          children,
          historical: !!version,
          canMaintain: roots.can_maintain && (children?.can_maintain ?? true),
          seenRootCursors: [],
          seenChildCursors: [],
        }
      },
      (bundle) => !bundle.selected && !bundle.roots.items.length,
    )
    if (!accepted && own === generation) handle(resource.state.error)
    return accepted
  }
  async function more(which: 'roots' | 'children') {
    const current = resource.state.data
    if (!scope || !current || resource.state.pending) return false
    const page = current[which]
    if (!page?.next_cursor) return false
    const own = generation
    const projectId = scope.projectId
    const cursor = page.next_cursor
    const seen = which === 'roots' ? current.seenRootCursors : current.seenChildCursors
    const accepted = await resource.load(async (signal) => {
      if (seen.includes(cursor) || seen.length >= 99) throw new ApiFailure(0, 'invalid-response')
      const next = await client.list(
        projectId,
        which === 'roots'
          ? { kind: 'site', cursor }
          : { parentId: current.selected!.asset_id, cursor },
        signal,
      )
      if (next.next_cursor === cursor || (next.next_cursor && seen.includes(next.next_cursor)))
        throw new ApiFailure(0, 'invalid-response')
      return {
        ...current,
        [which]: mergePage(page, next),
        canMaintain: current.canMaintain && next.can_maintain,
        [which === 'roots' ? 'seenRootCursors' : 'seenChildCursors']: [...seen, cursor],
      }
    })
    if (!accepted && own === generation) handle(resource.state.error)
    return accepted
  }
  async function loadHistory(more = false) {
    if (!scope || !selectedId || history.state.pending) return false
    const own = generation
    const projectId = scope.projectId
    const assetId = selectedId
    const previous = more ? history.state.data : null
    const cursor = previous?.next_cursor ?? null
    if (more && !cursor) return false
    if (!more) {
      history.cancel(true)
      historyCursors = new Set()
    }
    const accepted = await history.load(
      async (signal) => {
        if (cursor && (historyCursors.has(cursor) || historyCursors.size >= 99))
          throw new ApiFailure(0, 'invalid-response')
        const page = await client.history(projectId, assetId, cursor, signal)
        if (
          page.next_cursor &&
          (page.next_cursor === cursor || historyCursors.has(page.next_cursor))
        )
          throw new ApiFailure(0, 'invalid-response')
        return previous ? mergePage(previous, page, true) : page
      },
      (page) => !page.items.length,
    )
    if (accepted && cursor && own === generation) historyCursors.add(cursor)
    if (
      accepted &&
      own === generation &&
      history.state.data?.can_maintain === false &&
      resource.state.data
    )
      resource.state.data = { ...resource.state.data, canMaintain: false }
    if (!accepted && own === generation) handle(history.state.error)
    return accepted
  }
  return {
    state: resource.state,
    history: history.state,
    open,
    more,
    loadHistory,
    clear,
    refresh() {
      return scope ? open(scope, selectedId, selectedVersion) : Promise.resolve(false)
    },
    handleFailure: handle,
    dispose() {
      clear()
      disposed = true
      resource.dispose()
      history.dispose()
    },
  }
}
