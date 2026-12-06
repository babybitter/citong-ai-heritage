<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { reviewWorkbenchApi } from '../../services/review-workbench.ts'
import type {
  Review,
  SourceRef,
  ReviewEvidence,
  Candidate,
} from '../../services/review-workbench.ts'
import { createConditionPreviews } from '../../domain/condition-preview.ts'
import { readEvidencePreview } from '../../services/evidence-preview.ts'
import { ApiFailure, failureFeedback } from '../../services/transport.ts'
import ReviewAnnotationEditor from './ReviewAnnotationEditor.vue'
import RiskConclusionsPanel from './RiskConclusionsPanel.vue'
import VisualCandidatesPanel from './VisualCandidatesPanel.vue'
const props = defineProps<{
  project: string
  review: Review
  source: SourceRef
  csrf: string
  writable: boolean
  current: boolean
}>()
const emit = defineEmits<{
  denied: [failure: ApiFailure]
  readable: [value: boolean]
  candidate: [value: string]
  adoptVisual: [value: string]
}>()
const result = shallowRef<ReviewEvidence | null>(null),
  error = shallowRef<unknown>(),
  busy = ref(false)
const chosen = ref(''),
  fileId = ref(''),
  matches = ref<string[]>([])
const identity = computed(() =>
  [
    props.project,
    props.review.review_id,
    props.review.version,
    props.source.observation_id,
    props.source.observation_version,
    props.source.snapshot_id,
  ].join(':'),
)
const preview = createConditionPreviews()
let request: AbortController | null = null
const visited = new Set<string>()
function failed(failure: unknown) {
  error.value = failure
  if (failure instanceof ApiFailure && [401, 403, 404].includes(failure.status)) {
    preview.clear()
    result.value = null
    emit('readable', false)
    if (failure.status === 401) emit('denied', failure)
  }
}
async function load(more = false) {
  const prior = result.value
  if (busy.value || (more && !prior?.next_cursor)) return
  const controller = new AbortController()
  request = controller
  busy.value = true
  error.value = null
  try {
    const page = await reviewWorkbenchApi.evidence(
      props.project,
      props.review,
      props.source,
      more ? prior!.next_cursor : null,
      controller.signal,
    )
    if (controller.signal.aborted) return
    if (page.next_cursor && visited.has(page.next_cursor))
      throw new ApiFailure(0, 'invalid-response')
    if (more && prior) {
      if (
        JSON.stringify(prior.working_images) !== JSON.stringify(page.working_images) ||
        page.candidates.some((row) =>
          prior.candidates.some((old) => old.candidate_id === row.candidate_id),
        )
      )
        throw new ApiFailure(0, 'invalid-response')
      page.candidates = [...prior.candidates, ...page.candidates]
    }
    if (page.next_cursor) visited.add(page.next_cursor)
    result.value = page
    if (!more) fileId.value = page.observation.files[0]?.file_id ?? ''
    emit('readable', true)
  } catch (failure) {
    if (!controller.signal.aborted) failed(failure)
  } finally {
    if (request === controller) {
      busy.value = false
      request = null
    }
  }
}
watch(
  identity,
  () => {
    request?.abort()
    request = null
    busy.value = false
    preview.clear(identity.value)
    visited.clear()
    result.value = null
    chosen.value = fileId.value = ''
    matches.value = []
    error.value = null
    emit('readable', false)
    void load()
  },
  { immediate: true, flush: 'sync' },
)
onBeforeUnmount(() => {
  request?.abort()
  preview.clear()
})
const images = computed(() => [
  ...(result.value?.observation.files.map((f) => ({
    ...f,
    original_file_id: f.file_id,
    name: { overall: '全景', context: '环境与邻接', detail: '细部' }[f.role] + '原图',
  })) ?? []),
  ...(result.value?.working_images.map((i) => ({ ...i, name: '规范化工作图' })) ?? []),
])
const image = computed(() => images.value.find((i) => i.file_id === fileId.value))
const regions = computed(
  () => result.value?.candidates.filter((c) => c.region?.working_image_id === fileId.value) ?? [],
)
async function showImage(id: string) {
  const target = images.value.find((i) => i.file_id === id)
  if (!target) return
  if (fileId.value !== id) {
    preview.clear(identity.value)
    matches.value = []
  }
  fileId.value = id
  await preview.load(
    identity.value,
    id,
    (signal) => readEvidencePreview(props.project, target, props.csrf, signal),
    (failure) => {
      if (failure instanceof ApiFailure && [401, 403, 404].includes(failure.status)) failed(failure)
    },
  )
}
async function selectCandidate(candidate: Candidate) {
  chosen.value = candidate.candidate_id
  emit('candidate', chosen.value)
  matches.value = []
  if (candidate.region) await showImage(candidate.region.working_image_id)
}
type Point = { x: number; y: number }
const start = ref<Point | null>(null),
  end = ref<Point | null>(null)
function position(e: PointerEvent): Point {
  const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
  return {
    x: Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)),
    y: Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)),
  }
}
function down(e: PointerEvent) {
  if (e.button !== 0) return
  start.value = end.value = position(e)
  ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
}
function up(e: PointerEvent) {
  if (!start.value) return
  const a = start.value,
    b = position(e)
  const hits = regions.value.filter((c) => {
    const box = c.region!
    return (
      Math.max(a.x, b.x) >= box.x1 &&
      Math.min(a.x, b.x) <= box.x2 &&
      Math.max(a.y, b.y) >= box.y1 &&
      Math.min(a.y, b.y) <= box.y2
    )
  })
  matches.value = hits.map((c) => c.candidate_id)
  chosen.value = hits[0]?.candidate_id ?? ''
  emit('candidate', chosen.value)
  start.value = end.value = null
}
</script>
<template>
  <section aria-label="所选观察的证据">
    <p v-if="busy" role="status">正在读取精确版本的证据…</p>
    <p v-if="error" role="alert">
      {{ failureFeedback(error).message }}
      <button type="button" :disabled="busy" @click="load()">重新读取证据</button>
    </p>
    <template v-if="result">
      <h3>{{ result.observation.code }} · v{{ result.observation.version }}</h3>
      <p>{{ result.observation.description }}</p>
      <p>观察限制：{{ result.observation.limitations }}</p>
      <p>
        快照 {{ source.snapshot_id }} · 点位 {{ source.point_id }} / v{{ source.point_version }}
      </p>
      <div class="evidence-grid">
        <section>
          <h4>影像与区域</h4>
          <label
            >选择影像<select
              :value="fileId"
              @change="showImage(($event.target as HTMLSelectElement).value)"
            >
              <option v-for="i in images" :key="i.file_id" :value="i.file_id">
                {{ i.name }} · {{ i.file_id }}
              </option>
            </select></label
          >
          <button
            v-if="image && !preview.state[fileId]?.url"
            type="button"
            :disabled="preview.state[fileId]?.pending"
            @click="showImage(fileId)"
          >
            读取受控图片
          </button>
          <p v-if="preview.state[fileId]?.error" role="alert">
            {{ failureFeedback(preview.state[fileId]?.error).message }}
          </p>
          <div
            v-if="preview.state[fileId]?.url"
            class="image-plane"
            @pointerdown="down"
            @pointermove="start && (end = position($event))"
            @pointerup="up"
            @pointercancel="start = end = null"
          >
            <img :src="preview.state[fileId].url" :alt="image?.name" draggable="false" />
            <svg viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
              <rect
                v-for="c in regions"
                :key="c.candidate_id"
                :class="{ selected: chosen === c.candidate_id }"
                :x="c.region!.x1"
                :y="c.region!.y1"
                :width="c.region!.x2 - c.region!.x1"
                :height="c.region!.y2 - c.region!.y1"
              />
              <rect
                v-if="start && end"
                class="selection"
                :x="Math.min(start.x, end.x)"
                :y="Math.min(start.y, end.y)"
                :width="Math.abs(start.x - end.x)"
                :height="Math.abs(start.y - end.y)"
              />
            </svg>
          </div>
          <p v-if="regions.length">
            点击或拖选图像区域可定位候选。{{
              matches.length ? '命中 ' + matches.length + ' 项。' : ''
            }}
          </p>
        </section>
        <section>
          <h4>候选记录</h4>
          <p v-if="!result.candidates.length">该精确版本没有可读候选。</p>
          <ul>
            <li
              v-for="c in result.candidates"
              :key="c.candidate_id"
              :class="{ hit: matches.includes(c.candidate_id) }"
            >
              <button
                type="button"
                :aria-pressed="chosen === c.candidate_id"
                @click="selectCandidate(c)"
              >
                {{ c.label_hint || c.candidate_key }} ·
                {{ c.origin_kind === 'human' ? '人工候选' : '模型候选' }}
              </button>
              <p v-if="chosen === c.candidate_id">
                {{ c.reason }} · {{ c.region ? '与规范化图像区域绑定' : '未记录图像区域' }}
              </p>
            </li>
          </ul>
          <button v-if="result.next_cursor" type="button" :disabled="busy" @click="load(true)">
            继续读取候选
          </button>
        </section>
      </div>
      <RiskConclusionsPanel :project="project" :review="review" :source="source" />
      <VisualCandidatesPanel
        v-if="current && image"
        :key="identity + ':' + image.capture_id"
        :project="project"
        :capture="image.capture_id"
        :file="image.original_file_id"
        :csrf="csrf"
        :writable="writable"
        @adopt="emit('adoptVisual', $event)"
      />
      <ReviewAnnotationEditor
        v-if="image"
        :key="identity + ':' + image.original_file_id"
        :project-id="project"
        :review-id="review.review_id"
        :review-version="review.version"
        :observation-id="source.observation_id"
        :observation-version="source.observation_version"
        :file-id="image.original_file_id"
        :csrf="csrf"
        :writable="writable"
      />
    </template>
  </section>
</template>
<style scoped>
.evidence-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) minmax(0, 1fr);
  gap: 1rem;
}
section,
select {
  min-width: 0;
  max-width: 100%;
  overflow-wrap: anywhere;
}
.image-plane {
  position: relative;
  touch-action: none;
  user-select: none;
  margin-top: 0.65rem;
  line-height: 0;
}
.image-plane img {
  width: 100%;
  height: auto;
  display: block;
}
.image-plane svg {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}
rect {
  fill: #25403818;
  stroke: #ffe17b;
  stroke-width: 2;
  vector-effect: non-scaling-stroke;
}
rect.selected,
rect.selection {
  stroke: #ff5733;
  stroke-width: 4;
}
li.hit,
button[aria-pressed='true'] {
  outline: 2px solid var(--ct-accent, #42685c);
}
ul {
  padding-left: 1rem;
}
label {
  display: grid;
  gap: 0.3rem;
}
@media (max-width: 700px) {
  .evidence-grid {
    grid-template-columns: 1fr;
  }
}
</style>
