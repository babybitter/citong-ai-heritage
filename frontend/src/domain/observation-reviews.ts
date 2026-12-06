import { createCursorPager } from './async-resource.ts'
import type { Observation } from '../services/conditions.ts'
import type { ObservationReviewPage } from '../services/observation-reviews.ts'
import { ApiFailure } from '../services/transport.ts'

export function createObservationReviewController(
  read: (
    project: string,
    observation: Observation,
    cursor: string | null,
    signal: AbortSignal,
  ) => Promise<ObservationReviewPage>,
  restricted: (error: ApiFailure) => void,
) {
  let source: { project: string; observation: Observation } | null = null,
    generation = 0
  const pager = createCursorPager(
    (_scope, cursor, signal) => {
      if (!source) throw new ApiFailure(0, 'cancelled')
      return read(source.project, source.observation, cursor, signal)
    },
    (item) => item.decision.id,
  )
  return {
    state: pager.state,
    reset(scope: string, project: string, observation: Observation) {
      generation++
      source = scope ? { project, observation } : null
      pager.reset(scope)
    },
    async next() {
      const own = generation
      const accepted = await pager.next()
      if (
        !accepted &&
        own === generation &&
        pager.state.error instanceof ApiFailure &&
        [401, 403, 404].includes(pager.state.error.status)
      )
        restricted(pager.state.error)
      return accepted
    },
    dispose() {
      generation++
      source = null
      pager.dispose()
    },
  }
}
