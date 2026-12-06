import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { timestamp, versionString } from './api.ts'
import { createTransport } from './transport.ts'
import { choice, id, invalid, postHeaders, record, text } from './inspection-boundary.ts'

export type VideoAsset = components['schemas']['VideoAssetResponse']
export type VideoAssetPage = components['schemas']['VideoAssetPageResponse']
export type VideoFrame = components['schemas']['VideoFrameResponse']
export type VideoFramePage = components['schemas']['VideoFramePageResponse']
export type VideoFrameSelection = components['schemas']['VideoFrameSelectionResponse']
export type VideoSampleSummary = components['schemas']['VideoSampleSummaryResponse']
export type RegisterVideoInput = components['schemas']['RegisterVideoCommand']
export type StartExtractInput = components['schemas']['StartExtractCommand']
export type CancelExtractInput = components['schemas']['CancelExtractCommand']
export type SelectFramesInput = components['schemas']['SelectFramesCommand']

export const MAX_VIDEO_BYTES = 50 * 1024 * 1024
export const MAX_VIDEO_FRAMES = 60

const VIDEO_STATUSES = [
  'registered',
  'staged',
  'extracting',
  'extracted',
  'failed',
  'cancelled',
] as const

const FRAME_STATUSES = ['candidate', 'selected', 'discarded'] as const
const SOURCE_KINDS = ['field_record', 'user_provided', 'generated_fixture'] as const
const MEDIA_TYPES = ['video/mp4', 'video/quicktime'] as const

function sha256Hex(value: unknown): string {
  const s = text(value, 64)
  return /^[a-f0-9]{64}$/.test(s) ? s : invalid()
}

function intInRange(value: unknown, min: number, max: number): number {
  return typeof value === 'number' && Number.isInteger(value) && value >= min && value <= max
    ? value
    : invalid()
}

function optionalInt(value: unknown, min: number, max: number): number | null {
  return value === null || value === undefined ? null : intInRange(value, min, max)
}

function finiteNumber(value: unknown, min = 0): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= min ? value : invalid()
}

function optionalNumber(value: unknown, min = 0): number | null {
  return value === null || value === undefined ? null : finiteNumber(value, min)
}

function optionalText(value: unknown, max: number): string | null {
  return value === null || value === undefined ? null : text(value, max)
}

function stringList(value: unknown, maxItems: number, maxLen: number): string[] {
  if (!Array.isArray(value) || value.length > maxItems) return invalid()
  return value.map((item) => text(item, maxLen))
}

export function parseVideoAsset(
  value: unknown,
  projectId: string,
  expectedId?: string,
): VideoAsset {
  const item = record(value, [
    'id',
    'project_id',
    'point_id',
    'point_version',
    'execution_id',
    'filename',
    'media_type',
    'byte_length',
    'sha256',
    'source_kind',
    'source_reference',
    'duration_seconds',
    'width',
    'height',
    'codec_name',
    'is_vfr',
    'status',
    'version',
    'extraction_generation',
    'active_job_id',
    'candidate_count',
    'selected_count',
    'series_id',
    'sample_group_key',
    'last_error_code',
    'created_at',
    'updated_at',
  ])
  const parsed: VideoAsset = {
    id: id(item.id),
    project_id: id(item.project_id),
    point_id: id(item.point_id),
    point_version: versionString(item.point_version),
    execution_id:
      item.execution_id === null || item.execution_id === undefined ? null : id(item.execution_id),
    filename: text(item.filename, 255),
    media_type: choice(item.media_type, MEDIA_TYPES),
    byte_length: intInRange(item.byte_length, 1, MAX_VIDEO_BYTES),
    sha256: sha256Hex(item.sha256),
    source_kind: choice(item.source_kind, SOURCE_KINDS),
    source_reference: text(item.source_reference, 500),
    duration_seconds: optionalNumber(item.duration_seconds, 0),
    width: optionalInt(item.width, 1, 32768),
    height: optionalInt(item.height, 1, 32768),
    codec_name: optionalText(item.codec_name, 64),
    is_vfr:
      item.is_vfr === null || item.is_vfr === undefined
        ? null
        : typeof item.is_vfr === 'boolean'
          ? item.is_vfr
          : invalid(),
    status: choice(item.status, VIDEO_STATUSES),
    version: versionString(item.version),
    extraction_generation: intInRange(item.extraction_generation, 0, 1000000),
    active_job_id:
      item.active_job_id === null || item.active_job_id === undefined
        ? null
        : id(item.active_job_id),
    candidate_count: intInRange(item.candidate_count, 0, 10000),
    selected_count: intInRange(item.selected_count, 0, 10000),
    series_id: text(item.series_id, 128),
    sample_group_key: text(item.sample_group_key, 200),
    last_error_code: optionalText(item.last_error_code, 128),
    created_at: timestamp(item.created_at),
    updated_at: timestamp(item.updated_at),
  }
  if (parsed.project_id !== id(projectId)) return invalid()
  if (expectedId && parsed.id !== id(expectedId)) return invalid()
  return parsed
}

export function parseVideoAssetPage(value: unknown, projectId: string): VideoAssetPage {
  const item = record(value, ['items', 'evaluated_at'])
  if (!Array.isArray(item.items)) return invalid()
  return {
    items: item.items.map((row) => parseVideoAsset(row, projectId)),
    evaluated_at: timestamp(item.evaluated_at),
  }
}

export function parseVideoFrame(value: unknown, projectId: string, videoId: string): VideoFrame {
  const item = record(value, [
    'id',
    'video_id',
    'extraction_generation',
    'job_id',
    'frame_index',
    'timestamp_ms',
    'pts_seconds',
    'media_type',
    'width',
    'height',
    'byte_length',
    'frame_sha256',
    'extraction_params',
    'series_id',
    'sample_group_key',
    'status',
    'created_at',
  ])
  if (item.media_type !== 'image/png') return invalid()
  if (
    !item.extraction_params ||
    typeof item.extraction_params !== 'object' ||
    Array.isArray(item.extraction_params)
  )
    return invalid()
  void projectId
  const parsed: VideoFrame = {
    id: id(item.id),
    video_id: id(item.video_id),
    extraction_generation: intInRange(item.extraction_generation, 1, 1000000),
    job_id: id(item.job_id),
    frame_index: intInRange(item.frame_index, 1, 100000),
    timestamp_ms: intInRange(item.timestamp_ms, 0, 86400000),
    pts_seconds: finiteNumber(item.pts_seconds, 0),
    media_type: 'image/png',
    width: intInRange(item.width, 1, 32768),
    height: intInRange(item.height, 1, 32768),
    byte_length: intInRange(item.byte_length, 1, 50 * 1024 * 1024),
    frame_sha256: sha256Hex(item.frame_sha256),
    extraction_params: item.extraction_params as Record<string, unknown>,
    series_id: text(item.series_id, 128),
    sample_group_key: text(item.sample_group_key, 200),
    status: choice(item.status, FRAME_STATUSES),
    created_at: timestamp(item.created_at),
  }
  if (parsed.video_id !== id(videoId)) return invalid()
  return parsed
}

export function parseVideoFramePage(
  value: unknown,
  projectId: string,
  videoId: string,
): VideoFramePage {
  const item = record(value, ['video_id', 'items', 'evaluated_at'])
  if (id(item.video_id) !== id(videoId) || !Array.isArray(item.items)) return invalid()
  return {
    video_id: id(item.video_id),
    items: item.items.map((row) => parseVideoFrame(row, projectId, videoId)),
    evaluated_at: timestamp(item.evaluated_at),
  }
}

export function parseVideoFrameSelection(
  value: unknown,
  projectId: string,
  videoId: string,
): VideoFrameSelection {
  const item = record(value, [
    'video',
    'selection_ids',
    'selected_frame_ids',
    'selected_frame_count',
    'independent_sample_group_count',
    'sample_group_keys',
  ])
  if (!Array.isArray(item.selection_ids) || !Array.isArray(item.selected_frame_ids))
    return invalid()
  return {
    video: parseVideoAsset(item.video, projectId, videoId),
    selection_ids: item.selection_ids.map((s) => id(s)),
    selected_frame_ids: item.selected_frame_ids.map((s) => id(s)),
    selected_frame_count: intInRange(item.selected_frame_count, 1, 10000),
    independent_sample_group_count: intInRange(item.independent_sample_group_count, 1, 10000),
    sample_group_keys: stringList(item.sample_group_keys, 200, 200),
  }
}

export function parseVideoSampleSummary(value: unknown, projectId: string): VideoSampleSummary {
  const item = record(value, [
    'project_id',
    'point_id',
    'candidate_frame_count',
    'selected_frame_count',
    'independent_sample_group_count',
    'sample_group_keys',
    'series_ids',
    'evaluated_at',
  ])
  if (id(item.project_id) !== id(projectId)) return invalid()
  return {
    project_id: id(item.project_id),
    point_id: item.point_id === null || item.point_id === undefined ? null : id(item.point_id),
    candidate_frame_count: intInRange(item.candidate_frame_count, 0, 100000),
    selected_frame_count: intInRange(item.selected_frame_count, 0, 100000),
    independent_sample_group_count: intInRange(item.independent_sample_group_count, 0, 100000),
    sample_group_keys: stringList(item.sample_group_keys, 500, 200),
    series_ids: stringList(item.series_ids, 500, 128),
    evaluated_at: timestamp(item.evaluated_at),
  }
}

export async function videoDigest(file: Blob): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer())
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
}

export function createVideoApi(request = createTransport(undefined, 45000)) {
  const base = (projectId: string) => `/api/projects/${id(projectId)}/videos`
  return {
    async list(projectId: string, pointId?: string, signal?: AbortSignal) {
      const query = pointId ? `?point_id=${encodeURIComponent(id(pointId))}` : ''
      return parseVideoAssetPage(await request(`${base(projectId)}${query}`, { signal }), projectId)
    },
    async sampleSummary(projectId: string, pointId?: string, signal?: AbortSignal) {
      const query = pointId ? `?point_id=${encodeURIComponent(id(pointId))}` : ''
      return parseVideoSampleSummary(
        await request(`${base(projectId)}/sample-summary${query}`, { signal }),
        projectId,
      )
    },
    async detail(projectId: string, videoId: string, signal?: AbortSignal) {
      return parseVideoAsset(
        await request(`${base(projectId)}/${id(videoId)}`, { signal }),
        projectId,
        videoId,
      )
    },
    async register(
      projectId: string,
      input: RegisterVideoInput,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      return parseVideoAsset(
        await request(base(projectId), {
          method: 'POST',
          headers: postHeaders(csrf, key),
          body: JSON.stringify(input),
          signal,
        }),
        projectId,
      )
    },
    async uploadContent(
      projectId: string,
      videoId: string,
      version: string,
      file: Blob,
      csrf: string,
      signal?: AbortSignal,
    ) {
      const headers = postHeaders(csrf, 'video-content-upload')
      return parseVideoAsset(
        await request(`${base(projectId)}/${id(videoId)}/content`, {
          method: 'PUT',
          headers: {
            'Content-Type': 'application/octet-stream',
            'X-CSRF-Token': headers['X-CSRF-Token'],
            'X-Video-Version': versionString(version),
          },
          body: file,
          signal,
        }),
        projectId,
        videoId,
      )
    },
    async extract(
      projectId: string,
      videoId: string,
      input: StartExtractInput,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      return parseVideoAsset(
        await request(`${base(projectId)}/${id(videoId)}/extract`, {
          method: 'POST',
          headers: postHeaders(csrf, key),
          body: JSON.stringify(input),
          signal,
        }),
        projectId,
        videoId,
      )
    },
    async cancel(
      projectId: string,
      videoId: string,
      input: CancelExtractInput,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      return parseVideoAsset(
        await request(`${base(projectId)}/${id(videoId)}/cancel`, {
          method: 'POST',
          headers: postHeaders(csrf, key),
          body: JSON.stringify(input),
          signal,
        }),
        projectId,
        videoId,
      )
    },
    async frames(
      projectId: string,
      videoId: string,
      status?: VideoFrame['status'],
      signal?: AbortSignal,
    ) {
      const query = status ? `?status=${encodeURIComponent(choice(status, FRAME_STATUSES))}` : ''
      return parseVideoFramePage(
        await request(`${base(projectId)}/${id(videoId)}/frames${query}`, { signal }),
        projectId,
        videoId,
      )
    },
    async selectFrames(
      projectId: string,
      videoId: string,
      input: SelectFramesInput,
      csrf: string,
      key: string,
      signal?: AbortSignal,
    ) {
      return parseVideoFrameSelection(
        await request(`${base(projectId)}/${id(videoId)}/select-frames`, {
          method: 'POST',
          headers: postHeaders(csrf, key),
          body: JSON.stringify(input),
          signal,
        }),
        projectId,
        videoId,
      )
    },
  }
}

export const videoApi = createVideoApi()
