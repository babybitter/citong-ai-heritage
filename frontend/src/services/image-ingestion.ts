import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import { timestamp, versionString } from './api.ts'
import { createTransport } from './transport.ts'
import { record, id, text, choice, invalid } from './inspection-boundary.ts'
import type { ConfirmedUpload } from './uploads.ts'
export type Ingestion = components['schemas']['UploadIngestionResponse']
type Hint = Ingestion['hints'][number]
export const ingestionHintLabels: Record<Hint, string> = {
  SHARPNESS_NOT_REVIEWED: '清晰度尚未人工检查',
  BLUR_REPORTED: '已人工标记模糊，建议补拍',
  EXPOSURE_NOT_REVIEWED: '曝光尚未人工检查',
  OVEREXPOSURE_REPORTED: '已人工标记过曝',
  UNDEREXPOSURE_REPORTED: '已人工标记欠曝',
  SCALE_NOT_REVIEWED: '标尺情况尚未人工检查',
  SCALE_ABSENT: '未见标尺，只能描述像素或相对关系',
  SCALE_UNCALIBRATED: '有标尺不等于已标定，不能换算毫米',
  CAPTURE_TIME_UNKNOWN: '拍摄时间未知',
  EXIF_TIMEZONE_MISSING: '图片时间缺少时区，未转换为确定时刻',
  EXIF_TIME_UNREADABLE: '无法可靠读取图片拍摄时间',
  GENERATED_FIXTURE_NOT_FIELD_CAPTURE: '此图片为生成测试素材，不是现场采集证据',
}
function integer(value: unknown, max: number) {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= max
    ? value
    : invalid()
}
function image(value: unknown): Ingestion['original'] {
  if (value === null) return null
  const item = record(value, [
    'file_id',
    'sha256',
    'byte_length',
    'media_type',
    'width',
    'height',
    'exif_orientation',
  ])
  const digest = text(item.sha256, 64)
  if (!/^[a-f0-9]{64}$/.test(digest)) return invalid()
  return {
    file_id: item.file_id === null ? null : id(item.file_id),
    sha256: digest,
    byte_length: integer(item.byte_length, 20971520),
    media_type: choice(item.media_type, ['image/png', 'image/jpeg', 'image/webp'] as const),
    width: integer(item.width, 16000),
    height: integer(item.height, 16000),
    exif_orientation: integer(item.exif_orientation, 8),
  }
}
export function parseIngestion(value: unknown, confirmed: ConfirmedUpload): Ingestion {
  const item = record(value, [
    'upload_id',
    'version',
    'state',
    'original',
    'normalized',
    'exif_time',
    'capture_time',
    'capture_time_recorded',
    'source_kind',
    'quality',
    'quality_source',
    'hints',
    'coordinate_convention',
    'transform_version',
    'diagnosis',
    'measurement_scope',
  ])
  const original = image(item.original),
    normalized = image(item.normalized)
  if (original && normalized) {
    const swap = original.exif_orientation >= 5
    if (
      normalized.media_type !== 'image/png' ||
      normalized.width !== (swap ? original.height : original.width) ||
      normalized.height !== (swap ? original.width : original.height)
    )
      return invalid()
  }
  if (
    id(item.upload_id) !== confirmed.upload_id ||
    versionString(item.version) !== confirmed.version ||
    item.state !== 'confirmed' ||
    !original ||
    !normalized ||
    original.file_id !== confirmed.file_id ||
    original.sha256 !== confirmed.file_sha256 ||
    original.byte_length !== confirmed.byte_length ||
    normalized.exif_orientation !== 1 ||
    !normalized.file_id ||
    item.capture_time_recorded !== true ||
    item.quality_source !== 'manual_input' ||
    item.coordinate_convention !== 'upright-normalized-0-1' ||
    item.transform_version !== 'exif-boundary-v1' ||
    item.diagnosis !== 'not_performed' ||
    item.measurement_scope !== 'pixels_or_relative_only'
  )
    return invalid()
  const exif = record(item.exif_time, ['status', 'local_time', 'captured_at']),
    capture = record(item.capture_time, ['captured_at', 'capture_time_source', 'time_certainty']),
    quality = record(item.quality, ['sharpness', 'exposure', 'scale', 'note'])
  const exifStatus = choice(exif.status, [
    'not_inspected',
    'missing',
    'unreadable',
    'invalid',
    'offset_missing',
    'available',
  ] as const)
  const exifDate = exif.captured_at === null ? null : timestamp(exif.captured_at)
  const localTime = exif.local_time === null ? null : text(exif.local_time, 19)
  if (
    (exifStatus === 'available') !== (exifDate !== null) ||
    (localTime && !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(localTime))
  )
    return invalid()
  const capturedAt = capture.captured_at === null ? null : timestamp(capture.captured_at),
    source = choice(capture.capture_time_source, ['unknown', 'exif', 'manual'] as const),
    certainty = choice(capture.time_certainty, ['unknown', 'known', 'estimated'] as const)
  if (
    (capturedAt === null) !== (source === 'unknown' && certainty === 'unknown') ||
    (capturedAt !== null && (source === 'unknown' || certainty === 'unknown'))
  )
    return invalid()
  const sourceKind = choice(item.source_kind, [
    'user_provided',
    'generated_fixture',
    'field_record',
  ] as const)
  if (sourceKind === 'generated_fixture' && capturedAt !== null) return invalid()
  if (
    !Array.isArray(item.hints) ||
    item.hints.length > 12 ||
    new Set(item.hints).size !== item.hints.length
  )
    return invalid()
  const hints = item.hints.map((hint) => choice(hint, Object.keys(ingestionHintLabels) as Hint[]))
  return {
    upload_id: confirmed.upload_id,
    version: confirmed.version,
    state: 'confirmed',
    original,
    normalized,
    exif_time: { status: exifStatus, local_time: localTime, captured_at: exifDate },
    capture_time: {
      captured_at: capturedAt,
      capture_time_source: source,
      time_certainty: certainty,
    },
    capture_time_recorded: true,
    source_kind: sourceKind,
    quality: {
      sharpness: choice(quality.sharpness, ['unknown', 'clear', 'blurred'] as const),
      exposure: choice(quality.exposure, [
        'unknown',
        'usable',
        'overexposed',
        'underexposed',
      ] as const),
      scale: choice(quality.scale, ['unknown', 'absent', 'present'] as const),
      note:
        quality.note === null
          ? null
          : typeof quality.note === 'string' && quality.note.length <= 500
            ? quality.note
            : invalid(),
    },
    quality_source: 'manual_input',
    hints,
    coordinate_convention: 'upright-normalized-0-1',
    transform_version: 'exif-boundary-v1',
    diagnosis: 'not_performed',
    measurement_scope: 'pixels_or_relative_only',
  }
}
export function createIngestionApi(request = createTransport()) {
  return async (projectId: string, confirmed: ConfirmedUpload, signal?: AbortSignal) =>
    parseIngestion(
      await request(`/api/projects/${id(projectId)}/uploads/${id(confirmed.upload_id)}/ingestion`, {
        signal,
      }),
      confirmed,
    )
}
export const readIngestion = createIngestionApi()
