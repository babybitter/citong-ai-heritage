import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { versionString } from './api.ts'
import { parseExecutionObservation } from './conditions.ts'
import { id, invalid, postHeaders, record, text } from './inspection-boundary.ts'
import { parseInspection } from './inspections.ts'
import { createTransport } from './transport.ts'

type Schemas = components['schemas']
export type Observation = Schemas['ObservationResponse']
export type EvidenceItem = Schemas['EvidenceItem']
export type SubmissionItem = Schemas['SubmissionItem']
export type CreateObservation = Schemas['CreateObservation']
export type ReviseObservation = Schemas['ReviseObservation']
export type BindEvidence = Schemas['BindEvidence']
export type SubmitInspection = Schemas['SubmitInspection']
export type SubmitSupplement = Schemas['SubmitSupplement']
export type SupplementRequirement = Schemas['SupplementRequirement']

export function createWorkbenchApi(request = createTransport()) {
  const base = (project: string, execution: string) =>
    `/api/projects/${id(project)}/inspections/${id(execution)}`
  async function post(
    path: string,
    body: object,
    csrf: string,
    key: string,
    outcome: 'created' | 'updated',
    signal?: AbortSignal,
  ) {
    const reply = record(
      await request(path, {
        method: 'POST',
        headers: postHeaders(csrf, key),
        body: JSON.stringify(body),
        signal,
      }),
      ['operation_id', 'state', 'outcome', 'result'],
    )
    id(reply.operation_id)
    if (reply.state !== 'succeeded' || reply.outcome !== outcome) return invalid()
    return reply.result
  }
  function checkWrite(value: unknown, project: string, execution: string, expected: string) {
    const result = parseExecutionObservation(value, project, execution)
    if (
      result.execution_version !== expected ||
      !['draft', 'needs_supplement'].includes(result.execution_state)
    )
      return invalid()
    return result
  }
  return {
    async supplementRequirements(
      inspection: ReturnType<typeof parseInspection>,
      signal?: AbortSignal,
    ): Promise<SupplementRequirement[]> {
      const { project_id: project, id: execution, version, points } = inspection
      const result = record(
        await request(
          `${base(project, execution)}/versions/${versionString(version)}/supplement-requirements`,
          { signal },
        ),
        ['project_id', 'execution_id', 'execution_version', 'items'],
      )
      if (
        id(result.project_id) !== project ||
        id(result.execution_id) !== execution ||
        versionString(result.execution_version) !== version ||
        !Array.isArray(result.items) ||
        !result.items.length ||
        result.items.length > 20
      )
        return invalid()
      return result.items.map((value) => {
        const item = record(value, ['point_id', 'point_version', 'requirement'])
        const requirement = text(item.requirement, 500)
        if (item.point_id === null && item.point_version === null)
          return { point_id: null, point_version: null, requirement }
        const point = id(item.point_id),
          revision = versionString(item.point_version)
        if (!points.some((p) => p.asset_id === point && p.asset_version === revision))
          return invalid()
        return { point_id: point, point_version: revision, requirement }
      })
    },
    async list(project: string, execution: string, signal?: AbortSignal): Promise<Observation[]> {
      const observations = new Map<string, Observation>()
      const cursors = new Set<string>()
      let cursor: string | null = null
      do {
        const query = new URLSearchParams({ limit: '20' })
        if (cursor) query.set('cursor', cursor)
        const page = record(
          await request(`${base(project, execution)}/observations?${query}`, { signal }),
          ['items', 'next_cursor'],
        )
        if (!Array.isArray(page.items) || page.items.length > 20) return invalid()
        for (const value of page.items) {
          const observation = parseExecutionObservation(value, project, execution)
          if (observations.has(observation.observation_id)) return invalid()
          observations.set(observation.observation_id, observation)
        }
        cursor = page.next_cursor === null ? null : text(page.next_cursor, 256)
        if (cursor) {
          if (page.items.length !== 20 || cursors.has(cursor)) return invalid()
          cursors.add(cursor)
        }
      } while (cursor)
      return [...observations.values()]
    },
    async create(
      project: string,
      execution: string,
      body: CreateObservation,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      const value = await post(
        `${base(project, execution)}/observations`,
        body,
        csrf,
        key,
        'created',
        signal,
      )
      const result = checkWrite(value, project, execution, body.expected_execution_version)
      if (
        result.code !== body.code ||
        result.point_id !== id(body.point_id) ||
        result.point_version !== body.point_version ||
        result.version !== '1' ||
        result.evidence_state !== 'unbound'
      )
        return invalid()
      return result
    },
    async revise(
      project: string,
      execution: string,
      observation: string,
      body: ReviseObservation,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      const value = await post(
        `${base(project, execution)}/observations/${id(observation)}/revisions`,
        body,
        csrf,
        key,
        'updated',
        signal,
      )
      const result = checkWrite(value, project, execution, body.expected_execution_version)
      if (
        result.observation_id !== id(observation) ||
        BigInt(result.version) <= BigInt(versionString(body.expected_version))
      )
        return invalid()
      return result
    },
    async bind(
      project: string,
      execution: string,
      observation: string,
      body: BindEvidence,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      const value = await post(
        `${base(project, execution)}/observations/${id(observation)}/evidence`,
        body,
        csrf,
        key,
        'updated',
        signal,
      )
      const result = checkWrite(value, project, execution, body.expected_execution_version)
      if (
        result.observation_id !== id(observation) ||
        result.evidence_state !== 'bound' ||
        BigInt(result.version) !== BigInt(versionString(body.expected_version)) + 1n ||
        result.files.length !== body.files.length ||
        !body.files.every((file) =>
          result.files.some(
            (saved) =>
              saved.file_id === file.file_id &&
              saved.capture_id === file.capture_id &&
              saved.role === file.role,
          ),
        )
      )
        return invalid()
      return result
    },
    async submit(
      project: string,
      execution: string,
      body: SubmitInspection,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      const result = parseInspection(
        await post(`${base(project, execution)}/submit`, body, csrf, key, 'updated', signal),
        project,
        execution,
      )
      if (
        result.state !== 'submitted' ||
        BigInt(result.version) !== BigInt(versionString(body.expected_version)) + 1n
      )
        return invalid()
      return result
    },
    async resubmit(
      project: string,
      execution: string,
      body: SubmitSupplement,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      const value = await post(
        `${base(project, execution)}/supplement`,
        body,
        csrf,
        key,
        'updated',
        signal,
      )
      const result = record(value, [
        'project_id',
        'execution_id',
        'execution_version',
        'state',
        'submitted_version',
      ])
      const version = versionString(result.execution_version)
      if (
        id(result.project_id) !== id(project) ||
        id(result.execution_id) !== id(execution) ||
        result.state !== 'submitted' ||
        result.submitted_version !== null ||
        BigInt(version) !== BigInt(versionString(body.expected_execution_version)) + 1n
      )
        return invalid()
      return { state: 'submitted' as const, execution_version: version }
    },
  }
}

export const workbenchApi = createWorkbenchApi()
