import type { components, paths } from '../../../packages/contracts/src/openapi.d.ts'

/** Generated real endpoints; network values still pass runtime parsers. */
export type Account = components['schemas']['AccountResponse']
export type Project = components['schemas']['ProjectResponse']
export type ProjectPage = components['schemas']['ProjectPageResponse']
export type Capabilities = components['schemas']['CapabilitiesResponse']
export type Credentials = components['schemas']['LoginRequest']
export type Session = components['schemas']['LoginResponse'] &
  Partial<Pick<components['schemas']['SessionResponse'], 'absolute_expires_at'>>
export type ApiPaths = paths
export interface ApiPort {
  session(signal?: AbortSignal): Promise<Session>
  login(credentials: Credentials, signal?: AbortSignal): Promise<Session>
  logout(csrf: string, signal?: AbortSignal): Promise<void>
  projects(cursor: string | null, signal?: AbortSignal): Promise<ProjectPage>
  capabilities(projectId: string, signal?: AbortSignal): Promise<Capabilities>
}
