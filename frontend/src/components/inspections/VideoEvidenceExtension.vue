<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Film } from '@lucide/vue'
import StatusTag from '../shared/StatusTag.vue'
import { ApiFailure, failureFeedback } from '../../services/transport.ts'
import {
  createVideoApi,
  MAX_VIDEO_BYTES,
  MAX_VIDEO_FRAMES,
  videoDigest,
  type VideoAsset,
  type VideoFrame,
  type VideoFrameSelection,
  type VideoSampleSummary,
} from '../../services/videos.ts'

const props = withDefaults(
  defineProps<{
    projectId: string
    pointId: string
    pointVersion: string
    executionId: string
    csrf: string
    available: boolean
    disabled?: boolean
  }>(),
  { disabled: false },
)

const emit = defineEmits<{
  selected: [
    payload: {
      videoId: string
      selectedFrameIds: string[]
      sampleGroupKeys: string[]
    },
  ]
}>()

const api = createVideoApi()

const open = ref(false)
const busy = ref(false)
const unavailableReason = ref('')
const notice = ref('')
const error = ref<unknown>(null)

const file = ref<File | null>(null)
const sourceKind = ref<'field_record' | 'user_provided' | 'generated_fixture'>('field_record')
const sourceReference = ref('')
const intervalSeconds = ref(5)
const maxFrames = ref(12)
const selectionReason = ref('')

const videos = ref<VideoAsset[]>([])
const activeVideoId = ref('')
const frames = ref<VideoFrame[]>([])
const checkedFrameIds = ref<string[]>([])
const summary = ref<VideoSampleSummary | null>(null)
const lastSelection = ref<VideoFrameSelection | null>(null)

const activeVideo = computed(() => videos.value.find((v) => v.id === activeVideoId.value) ?? null)

const statusLabels: Record<
  VideoAsset['status'],
  { label: string; tone: 'neutral' | 'information' | 'pending' | 'success' | 'error' }
> = {
  registered: { label: '已登记待上传', tone: 'neutral' },
  staged: { label: '已就绪待抽帧', tone: 'information' },
  extracting: { label: '后台抽帧中', tone: 'pending' },
  extracted: { label: '候选帧已提取', tone: 'success' },
  failed: { label: '抽帧失败', tone: 'error' },
  cancelled: { label: '抽帧已取消', tone: 'neutral' },
}

const errorDisplay = computed(() => {
  if (!error.value) return ''
  return failureFeedback(error.value).message
})

function handleFailure(err: unknown) {
  if (
    err instanceof ApiFailure &&
    err.status === 503 &&
    (err.code === 'VIDEO_EXTENSION_DISABLED' ||
      err.code === 'VIDEO_EXTENSION_UNAVAILABLE' ||
      err.code === 'VIDEO_TOOLCHAIN_UNAVAILABLE')
  ) {
    unavailableReason.value =
      failureFeedback(err).message ||
      '可选视频抽帧扩展已关闭或尚未就绪，可继续使用核心图片采集与观察记录流程。'
    error.value = null
    return
  }
  error.value = err
}

async function refresh() {
  if (!props.projectId || !props.pointId || busy.value) return
  busy.value = true
  error.value = null
  try {
    const [page, sum] = await Promise.all([
      api.list(props.projectId, props.pointId),
      api.sampleSummary(props.projectId, props.pointId),
    ])
    unavailableReason.value = ''
    videos.value = page.items
    summary.value = sum
    if (!videos.value.some((v) => v.id === activeVideoId.value)) {
      activeVideoId.value = videos.value[0]?.id ?? ''
    }
    if (activeVideoId.value) {
      const framePage = await api.frames(props.projectId, activeVideoId.value)
      frames.value = framePage.items
    } else {
      frames.value = []
    }
    checkedFrameIds.value = checkedFrameIds.value.filter((fid) =>
      frames.value.some((f) => f.id === fid && f.status === 'candidate'),
    )
  } catch (err) {
    handleFailure(err)
  } finally {
    busy.value = false
  }
}

async function pickVideo(videoId: string) {
  activeVideoId.value = videoId
  checkedFrameIds.value = []
  lastSelection.value = null
  if (!videoId) {
    frames.value = []
    return
  }
  busy.value = true
  error.value = null
  try {
    const framePage = await api.frames(props.projectId, videoId)
    frames.value = framePage.items
  } catch (err) {
    handleFailure(err)
  } finally {
    busy.value = false
  }
}

function chooseFile(event: Event) {
  const target = event.target as HTMLInputElement
  const picked = target.files?.[0] ?? null
  target.value = ''
  notice.value = ''
  error.value = null
  if (!picked) return
  if (picked.size < 1 || picked.size > MAX_VIDEO_BYTES) {
    notice.value = `视频体积必须在 1 字节至 ${Math.round(MAX_VIDEO_BYTES / (1024 * 1024))} MiB 之间。`
    return
  }
  const lower = picked.name.toLowerCase()
  if (!lower.endsWith('.mp4') && !lower.endsWith('.mov')) {
    notice.value = '仅支持 .mp4 或 .mov 视频扩展。'
    return
  }
  file.value = picked
}

async function uploadAndExtract() {
  if (!props.available || props.disabled || busy.value || !file.value) return
  if (!sourceReference.value.trim()) {
    notice.value = '请先填写视频来源编号与授权依据。'
    return
  }
  const interval = Number(intervalSeconds.value)
  const cap = Number(maxFrames.value)
  if (!Number.isFinite(interval) || interval < 1 || interval > 60) {
    notice.value = '抽帧间隔必须在 1–60 秒之间。'
    return
  }
  if (!Number.isInteger(cap) || cap < 1 || cap > MAX_VIDEO_FRAMES) {
    notice.value = `最大抽帧数必须在 1–${MAX_VIDEO_FRAMES} 之间。`
    return
  }
  busy.value = true
  error.value = null
  notice.value = ''
  try {
    const selectedFile = file.value
    const lower = selectedFile.name.toLowerCase()
    const mediaType = lower.endsWith('.mov') ? 'video/quicktime' : 'video/mp4'
    const sha256 = await videoDigest(selectedFile)
    const registered = await api.register(
      props.projectId,
      {
        point_id: props.pointId,
        point_version: props.pointVersion,
        execution_id: props.executionId,
        filename: selectedFile.name,
        media_type: mediaType,
        byte_length: selectedFile.size,
        sha256,
        source_kind: sourceKind.value,
        source_reference: sourceReference.value.trim(),
        reason: '巡检采集页登记可选视频扩展',
      },
      props.csrf,
      `video-reg-${crypto.randomUUID()}`,
    )
    const staged = await api.uploadContent(
      props.projectId,
      registered.id,
      registered.version,
      selectedFile,
      props.csrf,
    )
    const extracting = await api.extract(
      props.projectId,
      staged.id,
      {
        expected_version: staged.version,
        interval_seconds: interval,
        max_frames: cap,
        reason: '启动定间隔后台抽帧',
      },
      props.csrf,
      `video-ext-${crypto.randomUUID()}`,
    )
    activeVideoId.value = extracting.id
    file.value = null
    notice.value = '已提交后台定间隔抽帧，请刷新读取候选帧；未选中前不会进入正式观测。'
    await refresh()
  } catch (err) {
    handleFailure(err)
  } finally {
    busy.value = false
  }
}

async function restartExtract() {
  if (!activeVideo.value || busy.value) return
  busy.value = true
  error.value = null
  notice.value = ''
  try {
    await api.extract(
      props.projectId,
      activeVideo.value.id,
      {
        expected_version: activeVideo.value.version,
        interval_seconds: Number(intervalSeconds.value),
        max_frames: Number(maxFrames.value),
        reason: '重新发起定间隔抽帧',
      },
      props.csrf,
      `video-reext-${crypto.randomUUID()}`,
    )
    notice.value = '已按当前参数重新提交抽帧任务。'
    await refresh()
  } catch (err) {
    handleFailure(err)
  } finally {
    busy.value = false
  }
}

async function cancelExtract() {
  if (!activeVideo.value || busy.value) return
  busy.value = true
  error.value = null
  notice.value = ''
  try {
    await api.cancel(
      props.projectId,
      activeVideo.value.id,
      {
        expected_version: activeVideo.value.version,
        reason: '现场工作台取消视频抽帧',
      },
      props.csrf,
      `video-cancel-${crypto.randomUUID()}`,
    )
    notice.value = '已取消本次抽帧并登记状态；如需使用可调整参数后重新抽帧。'
    await refresh()
  } catch (err) {
    handleFailure(err)
  } finally {
    busy.value = false
  }
}

function toggleFrame(frameId: string) {
  if (checkedFrameIds.value.includes(frameId)) {
    checkedFrameIds.value = checkedFrameIds.value.filter((id) => id !== frameId)
  } else {
    checkedFrameIds.value = [...checkedFrameIds.value, frameId]
  }
}

async function confirmSelection() {
  if (!activeVideo.value || busy.value || !checkedFrameIds.value.length) return
  if (!selectionReason.value.trim()) {
    notice.value = '请填写人工选帧说明理由。'
    return
  }
  busy.value = true
  error.value = null
  notice.value = ''
  try {
    const result = await api.selectFrames(
      props.projectId,
      activeVideo.value.id,
      {
        expected_version: activeVideo.value.version,
        point_id: props.pointId,
        execution_id: props.executionId,
        frame_ids: checkedFrameIds.value,
        reason: selectionReason.value.trim(),
      },
      props.csrf,
      `video-sel-${crypto.randomUUID()}`,
    )
    lastSelection.value = result
    checkedFrameIds.value = []
    selectionReason.value = ''
    notice.value = `已确认选入 ${result.selected_frame_count} 帧（共享 ${result.independent_sample_group_count} 个独立样本分组），不会将连续帧夸大为独立现场样本。`
    emit('selected', {
      videoId: activeVideo.value.id,
      selectedFrameIds: result.selected_frame_ids,
      sampleGroupKeys: result.sample_group_keys,
    })
    await refresh()
  } catch (err) {
    handleFailure(err)
  } finally {
    busy.value = false
  }
}

function toggle() {
  open.value = !open.value
  if (open.value) void refresh()
}

watch(
  () => [props.projectId, props.pointId],
  () => {
    activeVideoId.value = ''
    videos.value = []
    frames.value = []
    checkedFrameIds.value = []
    lastSelection.value = null
    if (open.value) void refresh()
  },
)
</script>

<template>
  <section class="ct-video-ext" aria-label="可选视频抽帧与证据选择">
    <div class="ct-video-ext__header">
      <button type="button" :aria-expanded="open" :disabled="disabled" @click="toggle">
        <Film :size="18" aria-hidden="true" />
        {{ open ? '收起可选视频抽帧扩展' : '打开可选视频抽帧扩展（P2）' }}
      </button>
    </div>

    <div v-if="open" class="ct-video-ext__body">
      <p class="ct-muted">
        可选扩展：仅接受 MP4 / MOV（上限 50 MiB、120 秒、60
        帧）。抽取画面仅作为衍生候选帧，必须人工核对时间戳与来源并确认选帧后方可作为正式观察依据；同视频连续帧共享同一
        <code>sample_group_key</code> 与 <code>series_id</code>，不会作为多个独立样本扩大覆盖指标。
      </p>

      <p v-if="unavailableReason" class="ct-notice" role="status">
        {{ unavailableReason }}
      </p>

      <template v-else>
        <p v-if="notice" class="ct-notice" role="status">{{ notice }}</p>
        <p v-if="error" class="ct-video-ext__error" role="alert">{{ errorDisplay }}</p>

        <div class="ct-video-ext__upload">
          <label
            >来源类型
            <select v-model="sourceKind" :disabled="busy || !available">
              <option value="field_record">现场授权视频（field_record）</option>
              <option value="user_provided">用户提供录像（user_provided）</option>
              <option value="generated_fixture">受控测试样片（generated_fixture）</option>
            </select>
          </label>
          <label
            >来源与授权编号
            <input
              v-model="sourceReference"
              maxlength="240"
              placeholder="例如：SITE-001 巡检授权录像编号"
              :disabled="busy || !available"
            />
          </label>
          <div class="ct-video-ext__params">
            <label
              >定间隔（秒）
              <input
                v-model.number="intervalSeconds"
                type="number"
                min="1"
                max="60"
                step="1"
                :disabled="busy || !available"
              />
            </label>
            <label
              >单次最大帧数
              <input
                v-model.number="maxFrames"
                type="number"
                min="1"
                :max="MAX_VIDEO_FRAMES"
                step="1"
                :disabled="busy || !available"
              />
            </label>
          </div>
          <label class="ct-video-ext__file"
            >选择视频（.mp4 / .mov）
            <input
              type="file"
              accept="video/mp4,video/quicktime,.mp4,.mov"
              :disabled="busy || !available"
              @change="chooseFile"
            />
          </label>
          <div class="ct-button-row">
            <button type="button" :disabled="busy || !available || !file" @click="uploadAndExtract">
              上传并定间隔抽帧{{ file ? `（${file.name}）` : '' }}
            </button>
            <button type="button" :disabled="busy" @click="refresh">刷新视频与候选帧</button>
          </div>
        </div>

        <div v-if="summary" class="ct-video-ext__summary">
          <strong>样本分组汇总（防连续帧膨胀）：</strong>
          候选帧 {{ summary.candidate_frame_count }} 张 · 已正式选入
          {{ summary.selected_frame_count }} 帧 · 独立样本分组
          {{ summary.independent_sample_group_count }} 组
        </div>

        <div v-if="videos.length" class="ct-video-ext__list">
          <label
            >当前观察点关联视频
            <select
              :value="activeVideoId"
              :disabled="busy"
              @change="pickVideo(($event.target as HTMLSelectElement).value)"
            >
              <option v-for="v in videos" :key="v.id" :value="v.id">
                {{ v.filename }} · v{{ v.version }} · {{ statusLabels[v.status].label }}
              </option>
            </select>
          </label>

          <div v-if="activeVideo" class="ct-video-ext__detail">
            <StatusTag
              :label="statusLabels[activeVideo.status].label"
              :tone="statusLabels[activeVideo.status].tone"
            />
            <span>编号：{{ activeVideo.id }} · 版本 v{{ activeVideo.version }}</span>
            <span
              >编码：{{ activeVideo.codec_name || '未知' }} · VFR：{{
                activeVideo.is_vfr === true ? '是' : activeVideo.is_vfr === false ? '否' : '待检测'
              }}</span
            >
            <span>序列组：{{ activeVideo.sample_group_key }}</span>
            <span v-if="activeVideo.last_error_code"
              >最近错误码：{{ activeVideo.last_error_code }}</span
            >
            <div class="ct-button-row">
              <button
                v-if="activeVideo.status === 'extracting'"
                type="button"
                :disabled="busy || !available"
                @click="cancelExtract"
              >
                取消抽帧
              </button>
              <button
                v-if="['staged', 'failed', 'cancelled', 'extracted'].includes(activeVideo.status)"
                type="button"
                :disabled="busy || !available"
                @click="restartExtract"
              >
                重新按参数抽帧
              </button>
            </div>
          </div>

          <ul v-if="frames.length" class="ct-video-ext__frames">
            <li v-for="frame in frames" :key="frame.id">
              <label class="ct-video-ext__frame-check">
                <input
                  v-if="frame.status === 'candidate'"
                  type="checkbox"
                  :checked="checkedFrameIds.includes(frame.id)"
                  :disabled="busy || !available"
                  @change="toggleFrame(frame.id)"
                />
                <span>
                  第 {{ frame.frame_index }} 帧 · {{ frame.timestamp_ms }} ms（PTS
                  {{ frame.pts_seconds.toFixed(2) }}s）· {{ frame.width }}×{{ frame.height }}
                </span>
              </label>
              <StatusTag
                :label="
                  frame.status === 'candidate'
                    ? '仅候选（未入观测）'
                    : frame.status === 'selected'
                      ? '已选为正式证据'
                      : '已作废'
                "
                :tone="
                  frame.status === 'selected'
                    ? 'success'
                    : frame.status === 'candidate'
                      ? 'pending'
                      : 'neutral'
                "
              />
              <span class="ct-muted">
                SHA-256: {{ frame.frame_sha256.slice(0, 12) }}… · 分组 {{ frame.sample_group_key }}
              </span>
            </li>
          </ul>

          <div
            v-if="frames.some((f) => f.status === 'candidate') && available"
            class="ct-video-ext__confirm"
          >
            <label
              >选帧依据理由（将写入只追加选帧审计）
              <input
                v-model="selectionReason"
                maxlength="500"
                placeholder="例如：核对 00:05 与 00:10 关键细节清晰后选入"
                :disabled="busy"
              />
            </label>
            <button
              type="button"
              :disabled="busy || !checkedFrameIds.length || !selectionReason.trim()"
              @click="confirmSelection"
            >
              确认选帧进入观察证据（已勾 {{ checkedFrameIds.length }} 帧）
            </button>
          </div>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.ct-video-ext {
  margin: 16px 0;
  padding: 16px 20px;
  border: 1px dashed var(--ct-border);
  border-radius: 12px;
  background: var(--ct-surface);
}
.ct-video-ext__header button {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.ct-video-ext__body {
  margin-top: 14px;
  display: grid;
  gap: 14px;
}
.ct-video-ext__upload,
.ct-video-ext__confirm {
  display: grid;
  gap: 10px;
}
.ct-video-ext__params {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}
.ct-video-ext__detail {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 16px;
  align-items: center;
  padding: 12px;
  border: 1px solid var(--ct-border);
  border-radius: 8px;
}
.ct-video-ext__summary {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--ct-background);
}
.ct-video-ext__frames {
  list-style: none;
  padding: 0;
  margin: 0;
  display: grid;
  gap: 10px;
}
.ct-video-ext__frames li {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  align-items: center;
  padding: 10px 12px;
  border: 1px solid var(--ct-border);
  border-radius: 8px;
}
.ct-video-ext__frame-check {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.ct-video-ext__error {
  color: var(--ct-error);
}
</style>
