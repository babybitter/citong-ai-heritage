import { createLatestResource } from './async-resource.ts'
import type { ArchiveScope } from './archive.ts'
import type { Asset, AssetApi } from '../services/assets.ts'
import type {
  Candidate,
  Condition,
  ConditionApi,
  ConditionPage,
  EventDetail,
  EventPage,
  Link,
  Observation,
} from '../services/conditions.ts'
import { ApiFailure } from '../services/transport.ts'

export interface SourceRecord {
  candidate: Candidate
  observation: Observation | null
  link: Link
}
export interface ConditionBundle {
  component: Asset
  condition: Condition | null
  current: Condition | null
  page: ConditionPage | null
  history: EventPage | null
  selectedEvent: EventDetail | null
  sources: SourceRecord[]
  comparisonSources: SourceRecord[]
  historical: boolean
}
export const observationKey = (source: SourceRecord) =>
  `${source.candidate.observation_id}:${source.candidate.observation_version}`
export function timeText(value: string | null, certainty?: string) {
  return value === null || certainty === 'unknown'
    ? '未知（未记录）'
    : new Date(value).toLocaleString('zh-CN', { hour12: false }) +
        (certainty === 'estimated' ? '（估计）' : '')
}
function merged<T>(before: T[], after: T[], key: (row: T) => string) {
  const result = [...before, ...after]
  if (new Set(result.map(key)).size !== result.length) throw new ApiFailure(0, 'invalid-response')
  return result
}
export function createConditionController(
  client: ConditionApi,
  assets: Pick<AssetApi, 'detail'>,
  restricted: (error: ApiFailure) => void,
) {
  const resource = createLatestResource<ConditionBundle>()
  let scope: ArchiveScope | null = null,
    componentId: string | undefined,
    conditionId: string | undefined,
    version: string | undefined
  let generation = 0
  const listCursors = new Set<string>(),
    eventCursors = new Set<string>()
  function clear() {
    generation++
    scope = null
    componentId = conditionId = version = undefined
    listCursors.clear()
    eventCursors.clear()
    resource.cancel(true)
  }
  function failure(error: unknown) {
    if (error instanceof ApiFailure && [401, 403, 404].includes(error.status)) {
      clear()
      resource.state.status = 'denied'
      resource.state.error = error
      restricted(error)
    }
  }
  async function readSources(
    project: string,
    component: string,
    links: Link[],
    signal: AbortSignal,
  ) {
    if (links.length > 200) throw new ApiFailure(0, 'invalid-response')
    const result: SourceRecord[] = []
    for (let offset = 0; offset < links.length; offset += 6) {
      const group = await Promise.all(
        links.slice(offset, offset + 6).map(async (link) => {
          const candidate = await client.candidate(project, link.candidate_id, signal)
          if (candidate.component_id !== component) throw new ApiFailure(0, 'invalid-response')
          return {
            link,
            candidate,
            observation: await client.observation(project, candidate, signal),
          }
        }),
      )
      signal.throwIfAborted()
      result.push(...group)
    }
    return result
  }
  async function eventSources(
    project: string,
    condition: Condition,
    eventId: string,
    signal: AbortSignal,
  ) {
    const event = await client.event(project, eventId, condition.component_id, signal)
    if (
      ![...event.condition_changes, ...event.association_changes, ...event.participants].some(
        (row) => row.condition_id === condition.condition_id,
      )
    )
      throw new ApiFailure(0, 'invalid-response')
    const refs = event.association_changes.filter(
      (row) => row.condition_id === condition.condition_id,
    )
    if (refs.length > 200) throw new ApiFailure(0, 'invalid-response')
    const links: Link[] = []
    for (let offset = 0; offset < refs.length; offset += 6) {
      links.push(
        ...(await Promise.all(
          refs
            .slice(offset, offset + 6)
            .map((row) => client.link(project, row.link_id, row.version, signal)),
        )),
      )
    }
    if (
      links.some(
        (link) => link.condition_id !== condition.condition_id || link.event_id !== eventId,
      )
    )
      throw new ApiFailure(0, 'invalid-response')
    return { event, sources: await readSources(project, condition.component_id, links, signal) }
  }
  async function open(
    next: ArchiveScope,
    component?: string,
    condition?: string,
    revision?: string,
  ) {
    clear()
    scope = { ...next }
    componentId = component
    conditionId = condition
    version = revision
    if (!component && !condition) return false
    const own = generation
    const accepted = await resource.load(
      async (signal) => {
        const selected = condition
          ? await client.detail(next.projectId, condition, revision, signal)
          : null
        const current =
          selected && revision
            ? await client.detail(next.projectId, selected.condition_id, undefined, signal)
            : selected
        const componentRecord = await assets.detail(
          next.projectId,
          selected?.component_id ?? component!,
          selected?.component_version,
          signal,
        )
        if (componentRecord.kind !== 'component') throw new ApiFailure(0, 'invalid-response')
        const bundle: ConditionBundle = {
          component: componentRecord,
          condition: selected,
          current,
          page: null,
          history: null,
          selectedEvent: null,
          sources: [],
          comparisonSources: [],
          historical: !!revision,
        }
        if (!selected)
          bundle.page = await client.list(next.projectId, componentRecord.asset_id, null, signal)
        else {
          bundle.history = await client.history(next.projectId, selected.condition_id, null, signal)
          if (revision) {
            const historical = await eventSources(
              next.projectId,
              selected,
              selected.event_id,
              signal,
            )
            bundle.selectedEvent = historical.event
            bundle.sources = historical.sources
          } else {
            const links = await client.links(next.projectId, selected.condition_id, signal)
            if (links.condition_version !== selected.version) throw new ApiFailure(409)
            bundle.sources = await readSources(
              next.projectId,
              selected.component_id,
              links.items,
              signal,
            )
          }
          bundle.comparisonSources = bundle.sources
        }
        return bundle
      },
      (bundle) => !!bundle.page && bundle.page.items.length === 0,
    )
    if (!accepted && own === generation) failure(resource.state.error)
    return accepted
  }
  async function more(kind: 'list' | 'events') {
    const old = resource.state.data,
      selectedScope = scope,
      own = generation
    if (!old || !selectedScope || resource.state.pending) return false
    const previous = kind === 'list' ? old.page : old.history
    if (!previous?.next_cursor) return false
    const cursor = previous.next_cursor,
      seen = kind === 'list' ? listCursors : eventCursors
    const accepted = await resource.load(async (signal) => {
      if (seen.has(cursor) || seen.size >= 99) throw new ApiFailure(0, 'invalid-response')
      if (kind === 'list') {
        const page = await client.list(
          selectedScope.projectId,
          old.component.asset_id,
          cursor,
          signal,
        )
        if (page.next_cursor && (page.next_cursor === cursor || seen.has(page.next_cursor)))
          throw new ApiFailure(0, 'invalid-response')
        return {
          ...old,
          page: { ...page, items: merged(old.page!.items, page.items, (row) => row.id) },
        }
      }
      const page = await client.history(
        selectedScope.projectId,
        old.condition!.condition_id,
        cursor,
        signal,
      )
      if (page.next_cursor && (page.next_cursor === cursor || seen.has(page.next_cursor)))
        throw new ApiFailure(0, 'invalid-response')
      return {
        ...old,
        history: { ...page, items: merged(old.history!.items, page.items, (row) => row.id) },
      }
    })
    if (own === generation) {
      if (accepted) seen.add(cursor)
      else if (
        kind === 'events' &&
        resource.state.error instanceof ApiFailure &&
        resource.state.error.status === 422 &&
        resource.state.error.code === 'REQUEST_VALIDATION_FAILED'
      ) {
        return open(selectedScope, componentId, conditionId, version)
      } else failure(resource.state.error)
    }
    return accepted
  }
  async function inspectEvent(eventId: string, selectedComparisons: readonly string[] = []) {
    const old = resource.state.data,
      selectedScope = scope,
      own = generation
    if (!old?.condition || !selectedScope || resource.state.pending) return false
    const accepted = await resource.load(async (signal) => {
      const result = await eventSources(selectedScope.projectId, old.condition!, eventId, signal)
      const byObservation = new Map(
        old.comparisonSources.map((source) => [observationKey(source), source]),
      )
      for (const source of result.sources) {
        const key = observationKey(source)
        byObservation.delete(key)
        byObservation.set(key, source)
      }
      const pinned = new Set(selectedComparisons.slice(0, 2))
      for (const key of byObservation.keys()) {
        if (byObservation.size <= 200) break
        if (!pinned.has(key)) byObservation.delete(key)
      }
      return {
        ...old,
        selectedEvent: result.event,
        sources: result.sources,
        comparisonSources: [...byObservation.values()],
      }
    })
    if (!accepted && own === generation) failure(resource.state.error)
    return accepted
  }
  return {
    state: resource.state,
    open,
    more,
    inspectEvent,
    clear,
    handleFailure: failure,
    refresh: () =>
      scope ? open(scope, componentId, conditionId, version) : Promise.resolve(false),
    dispose() {
      clear()
      resource.dispose()
    },
  }
}
