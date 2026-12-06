import type { UploadAttempt } from './capture-upload.ts'
import type { Ingestion } from '../services/image-ingestion.ts'

export const DRAFT_TTL_MS = 30 * 60 * 1000
export const MAX_DRAFT_BYTES = 80 * 1024 * 1024
export interface CaptureForm {
  material: string
  observation: string
  limitations: string
  privacyReference: string
  authorizationReference: string
  retentionReference: string
  capturedAt: string
  timeCertainty: 'known' | 'estimated'
  sharpness: 'unknown' | 'clear' | 'blurred'
  exposure: 'unknown' | 'usable' | 'overexposed' | 'underexposed'
  scale: 'unknown' | 'absent' | 'present'
  qualityNote: string
}
export function emptyCaptureForm(): CaptureForm {
  return {
    material: '',
    observation: '',
    limitations: '',
    privacyReference: '',
    authorizationReference: '',
    retentionReference: '',
    capturedAt: '',
    timeCertainty: 'estimated',
    sharpness: 'unknown',
    exposure: 'unknown',
    scale: 'unknown',
    qualityNote: '',
  }
}
export interface DraftPhoto {
  id: string
  file: File
  attempt: UploadAttempt | null
  ingestion?: Ingestion
}
export interface CaptureDraft {
  form: CaptureForm
  photos: DraftPhoto[]
  expiresAt: number
}
export interface CaptureScope {
  accountId: string
  actorId: string
  projectId: string
  authorizationVersion: string
}
export function captureScopeKey(scope: CaptureScope) {
  return [scope.accountId, scope.actorId, scope.projectId, scope.authorizationVersion].join(':')
}
export function captureDraftKey(
  scope: CaptureScope,
  executionId: string,
  executionVersion: string,
  pointId: string,
  pointVersion: string,
) {
  return [captureScopeKey(scope), executionId, executionVersion, pointId, pointVersion].join(':')
}
export function createCaptureDraftStore(
  now = () => Date.now(),
  schedule: typeof setTimeout = setTimeout,
  cancel: typeof clearTimeout = clearTimeout,
) {
  let scope = ''
  const drafts = new Map<string, CaptureDraft>()
  const timers = new Map<string, ReturnType<typeof setTimeout>>()
  function remove(key: string) {
    drafts.delete(key)
    const timer = timers.get(key)
    if (timer !== undefined) cancel(timer)
    timers.delete(key)
  }
  function clear() {
    for (const key of drafts.keys()) remove(key)
    scope = ''
  }
  function prune() {
    for (const [key, draft] of drafts) if (draft.expiresAt <= now()) remove(key)
  }
  return {
    bind(nextScope: string) {
      if (nextScope !== scope) {
        clear()
        scope = nextScope
      }
      prune()
    },
    save(key: string, form: CaptureForm, photos: DraftPhoto[]) {
      prune()
      if (!scope || !key.startsWith(scope + ':') || photos.length > 5)
        throw new Error('Invalid draft scope')
      if (!drafts.has(key) && drafts.size >= 5)
        throw new Error('最多暂存 5 个点位，请先返回已有点位清除不再需要的草稿。')
      const files = new Set([
        ...Array.from(drafts.entries())
          .filter(([id]) => id !== key)
          .flatMap(([, draft]) => draft.photos.map((photo) => photo.file)),
        ...photos.map((photo) => photo.file),
      ])
      if (Array.from(files).reduce((sum, file) => sum + file.size, 0) > MAX_DRAFT_BYTES)
        throw new Error('暂存照片总量不能超过 80 MiB，请先清除不再需要的草稿。')
      const draft = {
        form: { ...form },
        photos: photos.map((photo) => ({ ...photo })),
        expiresAt: now() + DRAFT_TTL_MS,
      }
      remove(key)
      drafts.set(key, draft)
      timers.set(
        key,
        schedule(() => remove(key), DRAFT_TTL_MS),
      )
      return draft.expiresAt
    },
    read(key: string): CaptureDraft | null {
      prune()
      if (!scope || !key.startsWith(scope + ':')) return null
      const draft = drafts.get(key)
      return draft
        ? { ...draft, form: { ...draft.form }, photos: draft.photos.map((photo) => ({ ...photo })) }
        : null
    },
    remove,
    clear,
    prune,
    hasSaved() {
      prune()
      return drafts.size > 0
    },
  }
}
export const captureDrafts = createCaptureDraftStore()
