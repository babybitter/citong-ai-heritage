/** T042 candidate display contracts. These are not an HTTP schema or authorization engine. */
export interface LoginCredentials {
  login_handle: string
  password: string
}

export type AuthFailureKind =
  'invalid-credentials' | 'rate-limited' | 'unavailable' | 'network' | 'validation'

export interface AuthFormFailure {
  kind: AuthFailureKind
  fields?: readonly ('login_handle' | 'password')[]
  /** Safe local catalog feedback, never a raw server message. */
  feedback?: { message: string; requestId?: string }
}

export interface AccountSummary {
  id: string
  display_name: string
  actor_subject_id: string
}

export interface ProjectOption {
  id: string
  name: string
}

/** Adapter output after current-project server capabilities and static T018 route resolution.
 * No roles or arbitrary href values enter this display component.
 */
export interface AuthorizedNavigationEntry {
  key: string
  label: string
  current: boolean
}

export type ShellContext =
  | {
      state: 'ready'
      project: ProjectOption
      navigation: readonly AuthorizedNavigationEntry[]
    }
  | { state: 'loading' | 'empty' | 'stale' | 'failed' | 'denied' | 'unavailable' }
