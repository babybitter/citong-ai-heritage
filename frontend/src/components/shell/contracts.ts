export interface LoginCredentials {
  login_handle: string
  password: string
}

export type AuthFailureKind =
  'invalid-credentials' | 'rate-limited' | 'unavailable' | 'network' | 'validation'

export interface AuthFormFailure {
  kind: AuthFailureKind
  fields?: readonly ('login_handle' | 'password')[]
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
