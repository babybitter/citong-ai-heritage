import { choice, id, invalid, postHeaders, record, text } from './inspection-boundary.ts'
import { timestamp, versionString } from './api.ts'
import { reviewFilePath } from './review-annotations.ts'
import type { AnnotationImage, AnnotationScope, Point } from './review-annotations.ts'
import { createTransport } from './transport.ts'

export const measurementLimits = {
  scale_missing: '画面缺少标尺',
  scale_unreviewed: '标尺未经核对',
  blur_reported: '画面模糊',
  sharpness_unreviewed: '清晰度未经核对',
  exposure_not_usable: '曝光缺少可用记录',
  calibration_absent: '尚无该图的授权校准记录',
  calibration_invalid: '校准记录不完整',
  calibration_expired: '校准记录不在有效期内',
  image_mismatch: '校准与工作图不一致',
  view_not_supported: '视角未经正投影核验或为斜拍',
  distance_out_of_range: '拍摄距离超出适用范围',
  outside_calibrated_region: '测量线段超出校准区域',
  calculation_out_of_range: '超出可计算范围',
}
const request = createTransport()
const number = (v: unknown) =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : invalid()
function exact(v: unknown, p: Point) {
  return Array.isArray(v) && v.length === 2 && v.every((n, i) => n === p[i])
}
export function parseMeasurement(
  raw: unknown,
  image: Pick<
    AnnotationImage,
    'original_file_id' | 'file_id' | 'coordinate_space_id' | 'sha256' | 'width' | 'height'
  >,
  start: Point,
  end: Point,
) {
  const r = record(raw, [
    'original_file_id',
    'working_file_id',
    'coordinate_space_id',
    'working_sha256',
    'width',
    'height',
    'start',
    'end',
    'length_px',
    'physical',
    'limitations',
  ])
  if (
    id(r.original_file_id) !== image.original_file_id ||
    id(r.working_file_id) !== image.file_id ||
    id(r.coordinate_space_id) !== image.coordinate_space_id ||
    r.working_sha256 !== image.sha256 ||
    r.width !== image.width ||
    r.height !== image.height ||
    !exact(r.start, start) ||
    !exact(r.end, end) ||
    !Array.isArray(r.limitations)
  )
    return invalid()
  const px = number(r.length_px),
    expected = Math.hypot((end[0] - start[0]) * image.width, (end[1] - start[1]) * image.height)
  if (
    !expected ||
    Math.abs(px - expected) > 1e-10 * Math.max(expected, 1) ||
    (r.physical === null) !== r.limitations.length > 0
  )
    return invalid()
  const codes = r.limitations.map((v) =>
    choice(v, Object.keys(measurementLimits) as (keyof typeof measurementLimits)[]),
  )
  const reasons = codes.map((v) => measurementLimits[v])
  if (r.physical === null) return { px, reasons, codes, physical: null }
  const m = record(r.physical, [
    'length_mm',
    'error_bound_mm',
    'calibration_id',
    'calibration_sha256',
    'method',
    'assessment_ref',
    'working_distance_m',
  ])
  const length = number(m.length_mm),
    error = number(m.error_bound_mm),
    distance = number(m.working_distance_m)
  if (
    m.method !== 'coplanar_reference_segment' ||
    !length ||
    !error ||
    !distance ||
    typeof m.calibration_sha256 !== 'string' ||
    !/^[0-9a-f]{64}$/.test(m.calibration_sha256)
  )
    return invalid()
  return {
    px,
    reasons,
    codes,
    physical: {
      length,
      error,
      distance,
      calibration: id(m.calibration_id),
      calibrationHash: m.calibration_sha256,
      assessment: text(m.assessment_ref, 256),
    },
  }
}

export function validateReportMeasurement(
  raw: unknown,
  snapshot: string,
  originals: Set<string>,
  reviewVersion: string,
) {
  const row = record(raw, [
    'id',
    'source_snapshot_id',
    'review_version',
    'author_account_id',
    'created_at',
    'result',
  ])
  id(row.id)
  id(row.author_account_id)
  timestamp(row.created_at)
  if (
    id(row.source_snapshot_id) !== snapshot ||
    BigInt(versionString(row.review_version)) > BigInt(reviewVersion)
  )
    return invalid()
  if (!row.result || typeof row.result !== 'object') return invalid()
  const m = row.result as Record<string, unknown>
  function endpoint(value: unknown): Point {
    if (!Array.isArray(value) || value.length !== 2 || value.some((n) => number(n) > 1))
      return invalid()
    return [value[0], value[1]]
  }
  const original = id(m.original_file_id),
    width = number(m.width),
    height = number(m.height)
  if (
    !originals.has(original) ||
    !Number.isSafeInteger(width) ||
    !width ||
    !Number.isSafeInteger(height) ||
    !height ||
    typeof m.working_sha256 !== 'string' ||
    !/^[0-9a-f]{64}$/.test(m.working_sha256)
  )
    return invalid()
  parseMeasurement(
    m,
    {
      original_file_id: original,
      file_id: id(m.working_file_id),
      coordinate_space_id: id(m.coordinate_space_id),
      sha256: m.working_sha256,
      width,
      height,
    },
    endpoint(m.start),
    endpoint(m.end),
  )
}
export async function readMeasurement(
  scope: AnnotationScope,
  image: AnnotationImage,
  start: Point,
  end: Point,
  signal: AbortSignal,
) {
  const q = new URLSearchParams({
    working_file_id: id(image.file_id),
    coordinate_space_id: id(image.coordinate_space_id),
    x1: String(start[0]),
    y1: String(start[1]),
    x2: String(end[0]),
    y2: String(end[1]),
  })
  return parseMeasurement(
    await request(reviewFilePath(scope) + '/measurement?' + q, { signal }),
    image,
    start,
    end,
  )
}

export async function confirmMeasurement(
  scope: AnnotationScope,
  source: string,
  image: AnnotationImage,
  start: Point,
  end: Point,
  preview: ReturnType<typeof parseMeasurement>,
  csrf: string,
  key: string,
  signal: AbortSignal,
) {
  const saved = record(
    await request(reviewFilePath(scope) + '/measurement', {
      method: 'POST',
      headers: postHeaders(csrf, key),
      signal,
      body: JSON.stringify({
        source_snapshot_id: source,
        working_file_id: image.file_id,
        coordinate_space_id: image.coordinate_space_id,
        start,
        end,
        expected_limitations: preview.codes,
        expected_calibration_sha256: preview.physical?.calibrationHash ?? null,
      }),
    }),
    ['id', 'source_snapshot_id', 'review_version', 'author_account_id', 'created_at', 'result'],
  )
  if (
    id(saved.source_snapshot_id) !== source ||
    versionString(saved.review_version) !== scope.reviewVersion
  )
    return invalid()
  id(saved.author_account_id)
  timestamp(saved.created_at)
  parseMeasurement(saved.result, image, start, end)
  return id(saved.id)
}
