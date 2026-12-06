import type { components } from '../../../packages/contracts/src/openapi.d.ts'
import type { DraftPhoto } from './capture-draft.ts'
import type { Inspection } from '../services/inspections.ts'

export type SavedObservation = components['schemas']['ObservationResponse']
export type EvidenceItem = components['schemas']['EvidenceItem']
export type EvidenceRole = EvidenceItem['role']
export const roleNames: Record<EvidenceRole, string> = {
  overall: '全景',
  context: '环境与邻接',
  detail: '细部',
}

export function submissionProgress(
  inspection: Inspection,
  records: SavedObservation[],
  choices: Record<string, string>,
) {
  return inspection.points.map((point) => {
    const candidates = records.filter(
      (item) => item.point_id === point.asset_id && item.point_version === point.asset_version,
    )
    const selected =
      candidates.find((item) => item.observation_id === choices[point.asset_id]) ??
      (candidates.length === 1 && !choices[point.asset_id] ? candidates[0] : undefined)
    const item: components['schemas']['SubmissionItem'] | null =
      selected?.evidence_state === 'bound' &&
      selected.snapshot_id &&
      selected.manifest_sha256 &&
      selected.missing_roles.length === 0 &&
      selected.author_account_id === inspection.assignee_account_id
        ? {
            point_id: point.asset_id,
            observation_id: selected.observation_id,
            observation_version: selected.version,
            snapshot_id: selected.snapshot_id,
            manifest_sha256: selected.manifest_sha256,
          }
        : null
    return { point, candidates, selected, item }
  })
}

export function bindingFiles(
  observation: SavedObservation,
  photos: DraftPhoto[],
  roles: Record<string, EvidenceRole | ''>,
): EvidenceItem[] {
  const files = new Map<string, EvidenceItem>(
    observation.files.map(({ file_id, capture_id, role }) => [
      file_id,
      { file_id, capture_id, role },
    ]),
  )
  for (const photo of photos) {
    const upload = photo.attempt?.result
    if (!upload) throw new Error('当前点位仍有图片未确认接收，请完成上传或移除不采用的图片。')
    const previous = files.get(upload.file_id)
    if (previous && previous.capture_id !== upload.capture_id)
      throw new Error('图片采集记录不一致，请重新读取观察。')
    const role = roles[photo.id] || previous?.role
    if (!role) throw new Error('请为每张新图片选择证据用途。')
    files.set(upload.file_id, { file_id: upload.file_id, capture_id: upload.capture_id, role })
  }
  if (!files.size || files.size > 20) throw new Error('每条观察可绑定 1 至 20 张证据图片。')
  return [...files.values()]
}

export function createCommandRetry(newKey: () => string = () => crypto.randomUUID()) {
  let prior: { content: string; key: string } | null = null
  return {
    key(action: string, target: string, body: unknown) {
      const content = JSON.stringify([action, target, body])
      if (prior && prior.content !== content)
        throw new Error('上次操作结果尚未确认，请使用原内容重试或重新读取服务端记录。')
      prior ??= { content, key: newKey() }
      return prior.key
    },
    clear() {
      prior = null
    },
  }
}
