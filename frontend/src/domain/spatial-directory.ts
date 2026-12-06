import { computed, ref, shallowRef } from 'vue'
import { createCursorPager } from './async-resource.ts'
import { spatialPoints } from '../services/spatial.ts'
import type { SpatialPoint } from '../services/spatial.ts'

export function createSpatialDirectory(load = spatialPoints) {
  const coordinates = shallowRef(new Map<string, NonNullable<SpatialPoint['position']>>())
  const surveyId = ref<string | null>(null)
  let timer: ReturnType<typeof setTimeout> | undefined
  let wallDeadline = 0
  let monotonicDeadline = 0

  function clearCoordinates() {
    clearTimeout(timer)
    coordinates.value = new Map()
    surveyId.value = null
  }
  function checkExpiry() {
    clearTimeout(timer)
    if (surveyId.value === null) return
    const remaining = Math.min(wallDeadline - Date.now(), monotonicDeadline - performance.now())
    if (remaining <= 0) clearCoordinates()
    else timer = setTimeout(checkExpiry, Math.min(Math.ceil(remaining), 2_147_483_647))
  }

  const pager = createCursorPager<SpatialPoint>(
    async (project, cursor, signal) => {
      const wallStart = Date.now()
      const monotonicStart = performance.now()
      const page = await load(project, cursor, signal)
      signal.throwIfAborted()
      const survey = page.survey
      if (!survey || surveyId.value !== survey.sha256) clearCoordinates()
      if (survey) {
        const ttl = Date.parse(survey.validUntil) - Date.parse(survey.checkedAt) - 1
        const wallEnd = wallStart + ttl
        const monotonicEnd = monotonicStart + ttl
        wallDeadline = surveyId.value ? Math.min(wallDeadline, wallEnd) : wallEnd
        monotonicDeadline = surveyId.value
          ? Math.min(monotonicDeadline, monotonicEnd)
          : monotonicEnd
        surveyId.value = survey.sha256
        checkExpiry()
        if (surveyId.value !== null) {
          const next = new Map(coordinates.value)
          for (const point of page.items) if (point.position) next.set(point.id, point.position)
          coordinates.value = next
        }
      }
      return {
        items: page.items.map((point) => ({ ...point, position: null })),
        evaluated_at: page.evaluated_at,
        next_cursor: page.next_cursor,
      }
    },
    (p) => p.id,
  )
  const items = computed(() =>
    (pager.state.data?.items ?? []).map((p) => ({
      ...p,
      position: coordinates.value.get(p.id) ?? null,
    })),
  )
  return {
    state: pager.state,
    items,
    surveyId,
    checkExpiry,
    async next() {
      const accepted = await pager.next()
      if (!accepted && pager.state.error) clearCoordinates()
      return accepted
    },
    reset(project: string) {
      pager.reset(project)
      clearCoordinates()
    },
    dispose() {
      pager.dispose()
      clearCoordinates()
    },
  }
}
