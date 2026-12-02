import { createLatestResource } from './async-resource.ts'
import { ApiFailure, UUID } from '../services/transport.ts'
import { timestamp, versionString } from '../services/api.ts'

export const RUN_STATES = [
  'queued',
  'running',
  'delayed',
  'awaiting_human',
  'cancel_requested',
  'succeeded',
  'failed',
  'cancelled',
] as const
export interface RunSnapshot {
  project_id: string
  run_id: string
  version: string
  status: (typeof RUN_STATES)[number]
  progress: number | null
  evaluated_at: string
}
export interface RunPort {
  read(projectId: string, runId: string, signal: AbortSignal): Promise<unknown>
}
function parseRun(value: unknown, projectId: string, runId: string): RunSnapshot {
  if (!value || typeof value !== 'object' || Array.isArray(value))
    throw new ApiFailure(0, 'invalid-response')
  const v = value as Record<string, unknown>
  if (
    v.project_id !== projectId ||
    v.run_id !== runId ||
    !RUN_STATES.includes(v.status as RunSnapshot['status']) ||
    (v.progress !== null &&
      (typeof v.progress !== 'number' ||
        !Number.isFinite(v.progress) ||
        v.progress < 0 ||
        v.progress > 100))
  )
    throw new ApiFailure(0, 'invalid-response')
  return {
    project_id: projectId,
    run_id: runId,
    version: versionString(v.version),
    status: v.status as RunSnapshot['status'],
    progress: v.progress as number | null,
    evaluated_at: timestamp(v.evaluated_at),
  }
}
/** No default adapter, fake progress, timer completion or background cancel. Recreate with IDs to resume reading. */
export function createRunMonitor(port: RunPort) {
  const resource = createLatestResource<RunSnapshot>()
  let scope: { projectId: string; runId: string } | null = null
  return {
    state: resource.state,
    select(projectId: string, runId: string) {
      resource.cancel(true)
      if (!UUID.test(projectId) || !UUID.test(runId)) {
        scope = null
        throw new Error('Invalid run scope')
      }
      scope = { projectId: projectId.toLowerCase(), runId: runId.toLowerCase() }
    },
    refresh() {
      if (!scope) return Promise.resolve(false)
      const { projectId, runId } = scope
      const previous = resource.state.data
      return resource.load(async (signal) => {
        const value = parseRun(await port.read(projectId, runId, signal), projectId, runId)
        if (previous && BigInt(value.version) < BigInt(previous.version))
          throw new ApiFailure(0, 'invalid-response')
        return value
      })
    },
    stopReading() {
      resource.cancel()
    },
    dispose() {
      scope = null
      resource.dispose()
    },
  }
}
