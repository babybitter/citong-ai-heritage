import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { timestamp, versionString } from './api.ts'
import { createTransport } from './transport.ts'
import { record, text, id, invalid, choice, postHeaders } from './inspection-boundary.ts'
export type UploadInput = components['schemas']['InitializeUpload']
export type UploadStatus = components['schemas']['UploadStatus']
export type ConfirmedUpload = components['schemas']['ConfirmedResult']
export type InitializedUpload = components['schemas']['InitializedResult']
export type ConfirmInput = components['schemas']['ConfirmUpload']
export type UploadReply<T> = { pending: true; operationId: string } | { pending: false; result: T }
export function parseUploadStatus(value: unknown, target?: string): UploadStatus {
  const item = record(value, ['upload_id', 'version', 'state', 'expires_at'])
  const result = {
    upload_id: id(item.upload_id),
    version: versionString(item.version),
    state: choice(item.state, [
      'initialized',
      'receiving',
      'staged',
      'confirmed',
      'cancelled',
      'expired',
      'recoverable_failure',
      'rejected',
    ] as const),
    expires_at: timestamp(item.expires_at),
  }
  if (target && result.upload_id !== id(target)) return invalid()
  return result
}
function envelope(value: unknown) {
  if (value && typeof value === 'object' && 'state' in value) {
    const item = record(value, ['operation_id', 'state', 'request_id'])
    id(item.request_id)
    if (item.state !== 'in_progress') return invalid()
    return { pending: true as const, operationId: id(item.operation_id) }
  }
  const item = record(value, ['operation_id', 'result', 'request_id'])
  id(item.operation_id)
  id(item.request_id)
  return { pending: false as const, result: item.result }
}
export function parseInitializedUpload(value: unknown): UploadReply<InitializedUpload> {
  const item = envelope(value)
  if (item.pending) return item
  const result = parseUploadStatus(item.result)
  if (result.state !== 'initialized') return invalid()
  return { pending: false, result: { ...result, state: 'initialized' } }
}
export function parseConfirmedUpload(
  value: unknown,
  uploadId: string,
  input: ConfirmInput,
): UploadReply<ConfirmedUpload> {
  const item = envelope(value)
  if (item.pending) return item
  const result = record(item.result, [
    'upload_id',
    'version',
    'state',
    'file_id',
    'capture_id',
    'file_sha256',
    'byte_length',
    'byte_state',
    'observation_binding',
  ])
  if (
    result.state !== 'confirmed' ||
    result.byte_state !== 'storage_confirmed' ||
    result.observation_binding !== 'not_performed' ||
    result.file_sha256 !== input.expected_sha256 ||
    result.byte_length !== input.byte_length ||
    id(result.upload_id) !== id(uploadId) ||
    BigInt(versionString(result.version)) !== BigInt(input.expected_upload_version) + 1n
  )
    return invalid()
  return {
    pending: false,
    result: {
      upload_id: id(result.upload_id),
      version: versionString(result.version),
      state: 'confirmed',
      file_id: id(result.file_id),
      capture_id: id(result.capture_id),
      file_sha256: text(result.file_sha256, 64),
      byte_length: input.byte_length,
      byte_state: 'storage_confirmed',
      observation_binding: 'not_performed',
    },
  }
}
export function createUploadApi(request = createTransport(undefined, 45000)) {
  const base = (projectId: string) => `/api/projects/${id(projectId)}/uploads`
  return {
    async initialize(
      projectId: string,
      input: UploadInput,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      if (
        id(input.context_ref.project_id) !== id(projectId) ||
        id(input.asset_ref.project_id) !== id(projectId)
      )
        return invalid()
      return parseInitializedUpload(
        await request(base(projectId), {
          method: 'POST',
          headers: postHeaders(csrf, key),
          body: JSON.stringify(input),
          signal,
        }),
      )
    },
    async status(projectId: string, uploadId: string, signal?: AbortSignal) {
      return parseUploadStatus(
        await request(`${base(projectId)}/${id(uploadId)}`, { signal }),
        uploadId,
      )
    },
    async content(
      projectId: string,
      uploadId: string,
      version: string,
      file: File,
      csrf: string,
      signal?: AbortSignal,
    ) {
      const headers = postHeaders(csrf, 'content-request-placeholder')
      const result = await request(`${base(projectId)}/${id(uploadId)}/content`, {
        method: 'PUT',
        headers: {
          'Content-Type': 'application/octet-stream',
          'X-CSRF-Token': headers['X-CSRF-Token'],
          'X-Upload-Version': versionString(version),
        },
        body: file,
        signal,
      })
      if (result !== undefined) return invalid()
    },
    async confirm(
      projectId: string,
      uploadId: string,
      input: ConfirmInput,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      return parseConfirmedUpload(
        await request(`${base(projectId)}/${id(uploadId)}/confirm`, {
          method: 'POST',
          headers: postHeaders(csrf, key),
          body: JSON.stringify(input),
          signal,
        }),
        uploadId,
        input,
      )
    },
  }
}
export const uploadApi = createUploadApi()
