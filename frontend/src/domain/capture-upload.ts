import { shallowReactive } from 'vue'
import { ApiFailure } from '../services/transport.ts'
import { uploadApi } from '../services/uploads.ts'
import type { UploadInput, ConfirmInput, ConfirmedUpload } from '../services/uploads.ts'

export const MAX_PHOTO_BYTES = 20971520
export const MAX_PHOTOS = 5
export const MAX_SELECTION_BYTES = 40 * 1024 * 1024
export function validatePhoto(file: File) {
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type))
    return '请选择 JPEG、PNG 或 WebP 图片。'
  if (!file.size || file.size > MAX_PHOTO_BYTES) return '单张图片须大于 0 且不超过 20 MiB。'
  return null
}
export async function photoDigest(file: File) {
  const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  return Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, '0')).join('')
}
export function createUploadAttempt(
  file: File,
  input: UploadInput,
  newKey = () => crypto.randomUUID(),
) {
  if (
    validatePhoto(file) ||
    file.size !== input.byte_length ||
    file.type !== input.media_type ||
    !/^[a-f0-9]{64}$/.test(input.expected_sha256)
  )
    throw new Error('Invalid selected photo')
  return shallowReactive({
    file,
    input: JSON.parse(JSON.stringify(input)) as UploadInput,
    initializeKey: newKey(),
    confirmKey: newKey(),
    uploadId: null as string | null,
    confirmInput: null as ConfirmInput | null,
    result: null as ConfirmedUpload | null,
    phase: 'selected' as 'selected' | 'uploading' | 'waiting' | 'failed' | 'received',
    message: '',
    error: null as unknown,
    running: false,
  })
}
export type UploadAttempt = ReturnType<typeof createUploadAttempt>
export function canCorrectUpload(attempt: UploadAttempt) {
  return (
    !attempt.running &&
    !attempt.uploadId &&
    attempt.error instanceof ApiFailure &&
    [413, 415, 422].includes(attempt.error.status)
  )
}

export async function runUpload(
  attempt: UploadAttempt,
  csrf: string,
  signal: AbortSignal,
  api = uploadApi,
) {
  if (attempt.running || attempt.result) return
  attempt.running = true
  attempt.phase = 'uploading'
  attempt.error = null
  attempt.message = ''
  const current = () => signal.throwIfAborted()
  const wait = (message: string) => {
    attempt.phase = 'waiting'
    attempt.message = message
  }
  try {
    current()
    const projectId = attempt.input.context_ref.project_id
    if (!attempt.uploadId) {
      const initialized = await api.initialize(
        projectId,
        attempt.input,
        csrf,
        attempt.initializeKey,
        signal,
      )
      current()
      if (initialized.pending) {
        wait('初始化仍在处理，请稍后用原请求核对并重试。')
        return
      }
      attempt.uploadId = initialized.result.upload_id
    }
    if (!attempt.confirmInput) {
      let status = await api.status(projectId, attempt.uploadId, signal)
      current()
      if (['initialized', 'recoverable_failure'].includes(status.state)) {
        await api.content(projectId, attempt.uploadId, status.version, attempt.file, csrf, signal)
        current()
        status = await api.status(projectId, attempt.uploadId, signal)
        current()
      }
      if (status.state === 'receiving') {
        wait('服务端仍在接收，请稍后核对；不会并发重复传输。')
        return
      }
      if (status.state !== 'staged') {
        wait(
          `当前上传状态：${{ confirmed: '已确认，请联系管理员核对接收记录', cancelled: '已取消', expired: '已过期', rejected: '已拒绝', recoverable_failure: '传输可重试', initialized: '等待接收' }[status.state] ?? status.state}。文字与照片选择仍保留。`,
        )
        return
      }
      attempt.confirmInput = {
        expected_upload_version: status.version,
        expected_sha256: attempt.input.expected_sha256,
        byte_length: attempt.file.size,
        reason: attempt.input.reason,
      }
    }
    const confirmed = await api.confirm(
      projectId,
      attempt.uploadId,
      attempt.confirmInput,
      csrf,
      attempt.confirmKey,
      signal,
    )
    current()
    if (confirmed.pending) {
      wait('确认仍在处理，请稍后用原请求核对并重试。')
      return
    }
    attempt.result = confirmed.result
    attempt.phase = 'received'
    attempt.message = '服务端已确认接收图片。可在人工巡检工作台核对证据关联和提交状态。'
  } catch (error) {
    attempt.phase = 'failed'
    attempt.error = error
    if (error instanceof ApiFailure && [401, 403, 404].includes(error.status)) throw error
  } finally {
    attempt.running = false
  }
}
