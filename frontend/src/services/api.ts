import type {
  Account,
  ApiPort,
  Capabilities,
  Credentials,
  Project,
  ProjectPage,
  Session,
} from './contracts.ts'

import { ApiFailure, UUID, createTransport } from './transport.ts'
import { NAVIGATION_KEYS, PROJECT_ACTIONS } from './contract-runtime.ts'
export { ApiFailure, UUID } from './transport.ts'

function record(value: unknown): Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value))
    throw new ApiFailure(0, 'invalid-response')
  return value as Record<string, unknown>
}
function string(value: unknown, max = 4096): string {
  if (typeof value !== 'string' || !value.length || value.length > max)
    throw new ApiFailure(0, 'invalid-response')
  return value
}
function uuid(value: unknown): string {
  const id = string(value, 36)
  if (!UUID.test(id)) throw new ApiFailure(0, 'invalid-response')
  return id.toLowerCase()
}
function choices<T extends string>(value: unknown, allowed: readonly T[]): T[] {
  if (
    !Array.isArray(value) ||
    value.length > allowed.length ||
    new Set(value).size !== value.length ||
    !value.every((v) => typeof v === 'string' && allowed.includes(v as T))
  )
    throw new ApiFailure(0, 'invalid-response')
  return value as T[]
}
export function timestamp(value: unknown): string {
  const text = string(value, 64)
  const parts =
    /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?(?:Z|([+-])(\d{2}):(\d{2}))$/.exec(
      text,
    )
  if (!parts) throw new ApiFailure(0, 'invalid-response')
  const [year, month, day, hour, minute, second] = parts.slice(1, 7).map(Number)
  const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
  if (
    year < 1 ||
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > days[month - 1] ||
    hour > 23 ||
    minute > 59 ||
    second > 59 ||
    (parts[8] && (Number(parts[8]) > 23 || Number(parts[9]) > 59)) ||
    !Number.isFinite(Date.parse(text))
  )
    throw new ApiFailure(0, 'invalid-response')
  return text
}
export function versionString(value: unknown): string {
  const text = string(value, 19)
  if (!/^[1-9][0-9]*$/.test(text) || BigInt(text) > 9223372036854775807n)
    throw new ApiFailure(0, 'invalid-response')
  return text
}
function account(value: unknown): Account {
  const item = record(value)
  return {
    id: uuid(item.id),
    actor_subject_id: uuid(item.actor_subject_id),
    display_name: string(item.display_name),
  }
}
function project(value: unknown): Project {
  const item = record(value)
  return { id: uuid(item.id), name: string(item.name) }
}
export function parseSession(value: unknown, requireExpiry = false): Session {
  const item = record(value)
  const csrf = string(item.csrf_token, 128)
  if (!/^[A-Za-z0-9_-]{43}$/.test(csrf)) throw new ApiFailure(0, 'invalid-response')
  const expiry =
    item.absolute_expires_at === undefined && !requireExpiry
      ? {}
      : { absolute_expires_at: timestamp(item.absolute_expires_at) }
  return { account: account(item.account), csrf_token: csrf, ...expiry }
}
export function parseProjectPage(value: unknown): ProjectPage {
  const item = record(value)
  if (!Array.isArray(item.items) || item.items.length > 100)
    throw new ApiFailure(0, 'invalid-response')
  const items = item.items.map(project)
  if (new Set(items.map((p) => p.id)).size !== items.length)
    throw new ApiFailure(0, 'invalid-response')
  return {
    items,
    next_cursor: item.next_cursor === null ? null : string(item.next_cursor, 256),
    evaluated_at: timestamp(item.evaluated_at),
  }
}
export function parseCapabilities(value: unknown, requestedId: string): Capabilities {
  const item = record(value)
  const scope = project(item.project)
  const version = versionString(item.authorization_version)
  if (
    scope.id !== requestedId.toLowerCase() ||
    !/^[1-9][0-9]*$/.test(version) ||
    item.resource_action_evaluation !== 'required'
  )
    throw new ApiFailure(0, 'invalid-response')
  return {
    project: scope,
    authorization_version: version,
    policy_version: string(item.policy_version, 128),
    capability_policy_version: string(item.capability_policy_version, 128),
    evaluated_at: timestamp(item.evaluated_at),
    navigation_keys: choices(item.navigation_keys, NAVIGATION_KEYS),
    allowed_project_actions: choices(item.allowed_project_actions, PROJECT_ACTIONS),
    resource_action_evaluation: 'required',
  }
}

export function createApi(request = createTransport()): ApiPort {
  return {
    async session(signal) {
      return parseSession(await request('/api/auth/session', { signal }), true)
    },
    async login(credentials: Credentials, signal) {
      return parseSession(
        await request('/api/auth/login', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(credentials),
          signal,
        }),
      )
    },
    async logout(csrf, signal) {
      await request('/api/auth/logout', {
        method: 'POST',
        headers: { 'X-CSRF-Token': csrf },
        signal,
      })
    },
    async projects(cursor, signal) {
      const query = new URLSearchParams({ limit: '100' })
      if (cursor) query.set('cursor', cursor)
      return parseProjectPage(await request('/api/projects?' + query, { signal }))
    },
    async capabilities(projectId, signal) {
      if (!UUID.test(projectId)) throw new ApiFailure(404)
      return parseCapabilities(
        await request(`/api/projects/${projectId}/capabilities`, { signal }),
        projectId,
      )
    },
  }
}
export const api = createApi()
