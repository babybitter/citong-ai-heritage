import { ApiFailure, createTransport } from './transport.ts'
import { id, invalid, record, text } from './inspection-boundary.ts'
import { timestamp } from './api.ts'
import type { Observation } from './conditions.ts'

const MAX_BYTES = 20 * 1024 * 1024
export function createEvidencePreview(fetcher: typeof fetch = (...args) => fetch(...args)) {
  const request = createTransport(fetcher)
  return async (
    project: string,
    file: Pick<Observation['files'][number], 'file_id' | 'capture_id' | 'sha256'>,
    csrf: string,
    signal: AbortSignal,
  ) => {
    if (!/^[A-Za-z0-9_-]{43}$/.test(csrf)) return invalid()
    const base = `/api/projects/${id(project)}`
    const grant = record(
      await request(`${base}/evidence/${id(file.file_id)}/download-grants`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({ capture_id: id(file.capture_id) }),
        signal,
      }),
      ['grant_id', 'token', 'expires_at', 'content_path'],
    )
    const path = `${base}/download-grants/${id(grant.grant_id)}/content`
    const expiresAt = Date.parse(timestamp(grant.expires_at))
    if (grant.content_path !== path || expiresAt <= Date.now()) return invalid()
    const token = text(grant.token, 256)
    if (!/^[A-Za-z0-9._-]+$/.test(token)) return invalid()
    const combined = AbortSignal.any([signal, AbortSignal.timeout(45000)])
    let response: Response
    try {
      response = await fetcher(path, {
        credentials: 'same-origin',
        redirect: 'error',
        cache: 'no-store',
        signal: combined,
        headers: { 'X-Download-Token': token },
      })
    } catch {
      throw new ApiFailure(
        0,
        signal.aborted ? 'cancelled' : combined.aborted ? 'timeout' : 'network',
      )
    }
    if (!response.ok || response.status !== 200) {
      await response.body?.cancel()
      throw new ApiFailure(response.status)
    }
    const media = response.headers.get('content-type')?.split(';')[0].trim()
    if (!media || !['image/jpeg', 'image/png', 'image/webp'].includes(media) || !response.body) {
      await response.body?.cancel()
      return invalid()
    }
    const reader = response.body.getReader()
    const chunks: Uint8Array[] = []
    let length = 0
    const abort = () => {
      void reader.cancel().catch(() => {})
    }
    combined.addEventListener('abort', abort, { once: true })
    try {
      for (;;) {
        combined.throwIfAborted()
        const part = await reader.read()
        combined.throwIfAborted()
        if (part.done) break
        length += part.value.byteLength
        if (length > MAX_BYTES) {
          await reader.cancel()
          return invalid()
        }
        chunks.push(part.value)
      }
    } finally {
      combined.removeEventListener('abort', abort)
      reader.releaseLock()
    }
    if (!length) return invalid()
    const bytes = new Uint8Array(length)
    let offset = 0
    for (const chunk of chunks) {
      bytes.set(chunk, offset)
      offset += chunk.byteLength
    }
    const digest = Array.from(
      new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      (byte) => byte.toString(16).padStart(2, '0'),
    ).join('')
    if (digest !== file.sha256 || expiresAt <= Date.now()) return invalid()
    combined.throwIfAborted()
    return { blob: new Blob([bytes], { type: media }), expiresAt }
  }
}
export const readEvidencePreview = createEvidencePreview()
