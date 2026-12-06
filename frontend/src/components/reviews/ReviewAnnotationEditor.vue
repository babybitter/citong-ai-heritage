<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { annotationApi } from '../../services/review-annotations.ts'
import type {
  Annotation,
  AnnotationImage,
  AnnotationScope,
  Point,
  SaveAnnotation,
} from '../../services/review-annotations.ts'
import { readEvidencePreview } from '../../services/evidence-preview.ts'
import { ApiFailure, failureFeedback } from '../../services/transport.ts'
import { confirmMeasurement, readMeasurement } from '../../services/measurement.ts'
import { createLatestResource } from '../../domain/async-resource.ts'

const props = defineProps<AnnotationScope & { csrf: string | null; writable: boolean }>()
const open = ref(false),
  busy = ref(false),
  message = ref(''),
  source = ref(''),
  url = ref(''),
  cursor = ref<string | null>(null)
const image = shallowRef<AnnotationImage | null>(null),
  rows = shallowRef<Annotation[]>([]),
  selected = shallowRef<Annotation | null>(null)
const version = ref(''),
  mode = ref<'rect' | 'polygon'>('rect'),
  points = ref<Point[]>([]),
  label = ref(''),
  reason = ref('')
const layer = ref<SVGGElement | null>(null),
  zoom = ref(100),
  rotation = ref(0)
const measuring = ref(false),
  endpoints = ref<Point[]>([]),
  measurementKey = ref(''),
  recorded = ref('')
const measurement = createLatestResource<Awaited<ReturnType<typeof readMeasurement>>>()
const lengthDisplay = new Intl.NumberFormat('zh-CN', { maximumSignificantDigits: 5 })
function toggleMeasurement() {
  if (busy.value) return
  measuring.value = !measuring.value
  endpoints.value = []
  measurementKey.value = recorded.value = ''
  measurement.cancel(true)
}
function setEndpoint(x: number, y: number) {
  if (busy.value) return
  if (!Number.isFinite(x) || !Number.isFinite(y) || x < 0 || x > 1 || y < 0 || y > 1) return
  if (endpoints.value.length === 2) endpoints.value = []
  measurementKey.value = recorded.value = ''
  endpoints.value = [...endpoints.value, [x, y]]
  measurement.cancel(true)
  if (endpoints.value.length === 2 && image.value && url.value) {
    const [a, b] = endpoints.value
    const img = image.value
    void measurement.load((signal) => readMeasurement(props, img, a, b, signal))
  }
}
function enterEndpoint(event: Event) {
  const fields = new FormData(event.target as HTMLFormElement)
  setEndpoint(Number(fields.get('x')), Number(fields.get('y')))
}
const hasInput = ref(false),
  pending = shallowRef<{ key: string; body: SaveAnnotation } | null>(null)
let controller: AbortController | null = null,
  timer: ReturnType<typeof setTimeout> | undefined
const frozen = computed(() => !props.writable || busy.value || !url.value || !!pending.value)
const isOld = computed(
  () =>
    selected.value &&
    rows.value.some(
      (row) =>
        row.annotation_id === selected.value!.annotation_id &&
        row.version !== selected.value!.version,
    ),
)
function release() {
  measuring.value = false
  endpoints.value = []
  measurementKey.value = recorded.value = ''
  measurement.cancel(true)
  if (timer) clearTimeout(timer)
  if (url.value) URL.revokeObjectURL(url.value)
  url.value = ''
}
function reset() {
  controller?.abort()
  controller = null
  release()
  open.value = false
  busy.value = false
  message.value = ''
  rows.value = []
  image.value = null
  cursor.value = null
  pending.value = null
  pick(null)
}
watch(
  () => [
    props.projectId,
    props.reviewId,
    props.reviewVersion,
    props.observationId,
    props.observationVersion,
    props.fileId,
    props.csrf,
    props.writable,
  ],
  reset,
)
onBeforeUnmount(reset)
function pick(row: Annotation | null) {
  selected.value = row
  version.value = row?.version ?? ''
  label.value = row?.label ?? ''
  reason.value = ''
  mode.value = row?.geometry.type ?? 'rect'
  if (!row) points.value = []
  else if (row.geometry.type === 'rect') {
    const [a, b, c, d] = row.geometry.coordinates
    points.value = [
      [a, b],
      [c, d],
    ]
  } else points.value = row.geometry.coordinates.map((p) => [p[0], p[1]])
  hasInput.value = false
}
function confirmLeave() {
  return (
    !(hasInput.value || pending.value) || window.confirm('尚有未保存或未确认的标注，确定离开？')
  )
}
async function run(action: (signal: AbortSignal) => Promise<void>) {
  if (busy.value) return
  const job = new AbortController()
  controller = job
  busy.value = true
  message.value = ''
  try {
    await action(job.signal)
  } catch (e) {
    if (!job.signal.aborted) {
      if (e instanceof ApiFailure && [401, 403, 404].includes(e.status)) {
        reset()
      }
      message.value =
        e instanceof ApiFailure
          ? failureFeedback(e).message
          : e instanceof Error
            ? e.message
            : '操作未完成。'
    }
  } finally {
    if (controller === job) {
      busy.value = false
      controller = null
    }
  }
}
async function load(more = false) {
  await run(async (signal) => {
    const page = await annotationApi.page(props, more ? cursor.value : null, signal)
    signal.throwIfAborted()
    if (
      more &&
      (source.value !== page.source ||
        page.image.file_id !== image.value?.file_id ||
        page.items.some((i) => rows.value.some((r) => r.annotation_id === i.annotation_id)))
    )
      throw new ApiFailure(409)
    source.value = page.source
    image.value = page.image
    rows.value = more ? [...rows.value, ...page.items] : page.items
    cursor.value = page.next
    open.value = true
    if (!more) {
      pick(page.items[0] ?? null)
      release()
      if (!props.csrf) return
      const preview = await readEvidencePreview(props.projectId, page.image, props.csrf, signal)
      signal.throwIfAborted()
      url.value = URL.createObjectURL(preview.blob)
      timer = setTimeout(
        () => {
          release()
          message.value = '影像访问已到期，请重新读取。'
        },
        Math.max(0, preview.expiresAt - Date.now()),
      )
    }
  })
}
const transform = computed(() => {
  const i = image.value
  if (!i) return ''
  return [
    '',
    'translate(' + i.height + ' 0) rotate(90)',
    'translate(' + i.width + ' ' + i.height + ') rotate(180)',
    'translate(0 ' + i.width + ') rotate(270)',
  ][rotation.value]
})
const frame = computed(() => {
  const i = image.value
  if (!i) return ''
  return rotation.value % 2 ? `0 0 ${i.height} ${i.width}` : `0 0 ${i.width} ${i.height}`
})
const coords = computed(() => {
  const i = image.value
  return i ? points.value.map(([x, y]) => [x * i.width, y * i.height]) : []
})
function editPoints(action: 'reset' | 'append' | 'remove') {
  if (action === 'reset') points.value = []
  else if (action === 'append') points.value.push([0.5, 0.5])
  else points.value.pop()
  hasInput.value = true
}
function draw(e: MouseEvent) {
  if ((!measuring.value && (frozen.value || isOld.value)) || !image.value || !layer.value) return
  const m = layer.value.getScreenCTM()
  if (!m) return
  const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse())
  const x = pt.x / image.value.width,
    y = pt.y / image.value.height
  if (!Number.isFinite(x) || !Number.isFinite(y) || x < 0 || x > 1 || y < 0 || y > 1) return
  if (measuring.value) {
    setEndpoint(x, y)
    return
  }
  if (mode.value === 'rect' && points.value.length === 2) points.value = []
  if (points.value.length < 256) {
    points.value.push([x, y])
    hasInput.value = true
  }
}
async function save() {
  if (!props.csrf || !image.value || !props.writable || isOld.value || !url.value) return
  if (!pending.value) {
    if (points.value.some((point) => point.some((v) => !Number.isFinite(v) || v < 0 || v > 1))) {
      message.value = '请输入 0 到 1 之间的有效坐标。'
      return
    }
    if (!label.value.trim() || !reason.value.trim()) {
      message.value = '请填写标注名称与本次修改理由。'
      return
    }
    let geometry: SaveAnnotation['geometry']
    if (mode.value === 'rect') {
      if (points.value.length !== 2) {
        message.value = '请选择矩形的两个对角。'
        return
      }
      const [[a, b], [c, d]] = points.value
      if (a === c || b === d) {
        message.value = '矩形须有宽度和高度。'
        return
      }
      geometry = {
        type: 'rect',
        coordinates: [Math.min(a, c), Math.min(b, d), Math.max(a, c), Math.max(b, d)],
      }
    } else {
      if (points.value.length < 3) {
        message.value = '区域至少需要三个顶点。'
        return
      }
      geometry = { type: 'polygon', coordinates: points.value.map((p) => [p[0], p[1]]) }
    }
    pending.value = {
      key: crypto.randomUUID(),
      body: {
        source_snapshot_id: source.value,
        working_image_id: image.value.file_id,
        coordinate_space_id: image.value.coordinate_space_id,
        annotation_id: selected.value?.annotation_id ?? null,
        expected_version: selected.value?.version ?? null,
        geometry,
        label: label.value.trim(),
        reason: reason.value.trim(),
      },
    }
  }
  const saved = pending.value,
    img = image.value,
    csrf = props.csrf
  await run(async (signal) => {
    let row: Annotation
    try {
      row = await annotationApi.save(props, img, saved.body, csrf, saved.key, signal)
    } catch (e) {
      if (e instanceof ApiFailure && e.status > 0 && e.status < 500 && e.status !== 429)
        pending.value = null
      throw e
    }
    signal.throwIfAborted()
    rows.value = [row, ...rows.value.filter((r) => r.annotation_id !== row.annotation_id)]
    pending.value = null
    pick(row)
    message.value = '已保存标注 v' + row.version + '。'
  })
}
async function keepMeasurement() {
  const [start, end] = endpoints.value
  const preview = measurement.state.data,
    img = image.value,
    csrf = props.csrf
  if (
    !csrf ||
    !props.writable ||
    !img ||
    !url.value ||
    !preview ||
    !start ||
    !end ||
    recorded.value
  )
    return
  measurementKey.value ||= crypto.randomUUID()
  await run(async (signal) => {
    const id = await confirmMeasurement(
      props,
      source.value,
      img,
      start,
      end,
      preview,
      csrf,
      measurementKey.value,
      signal,
    )
    signal.throwIfAborted()
    recorded.value = id
  })
}
function changeRecord(e: Event) {
  const el = e.target as HTMLSelectElement
  if (confirmLeave()) {
    pending.value = null
    pick(rows.value.find((r) => r.annotation_id === el.value) ?? null)
  } else el.value = selected.value?.annotation_id ?? ''
}
async function recall() {
  if (!selected.value || !image.value || !confirmLeave()) return
  const identifier = selected.value.annotation_id,
    img = image.value
  await run(async (s) => {
    const row = await annotationApi.revision(props, img, identifier, version.value, s)
    s.throwIfAborted()
    pending.value = null
    pick(row)
  })
}
</script>
<template>
  <section class="ct-annotation">
    <button v-if="!open" type="button" :disabled="busy" @click="load()">查看影像标注</button>
    <p v-if="message" role="status">{{ message }}</p>
    <template v-if="open && image">
      <header>
        <h3>影像标注</h3>
        <button :disabled="busy" @click="confirmLeave() && reset()">关闭</button>
      </header>
      <p>
        原图 {{ image.raw_width }} × {{ image.raw_height }} 像素，EXIF 方向
        {{ image.orientation }}。标注以校正方向后的图像为准。
      </p>
      <label
        >标注记录<select
          :value="selected?.annotation_id ?? ''"
          :disabled="busy"
          @change="changeRecord"
        >
          <option value="">{{ writable ? '新建标注' : '请选择' }}</option>
          <option v-for="r in rows" :key="r.annotation_id" :value="r.annotation_id">
            {{ r.label }} · v{{ r.version }}
          </option>
        </select></label
      >
      <button v-if="cursor" :disabled="busy" @click="load(true)">加载更多标注</button>
      <template v-if="selected"
        ><label>历史版本<input v-model="version" inputmode="numeric" /></label
        ><button :disabled="busy" @click="recall">读取指定版本</button>
        <p>
          {{ selected.origin_kind === 'model' ? '模型原始标注' : '人工标注' }} · v{{
            selected.version
          }}
          · {{ selected.created_at }} · 账号 {{ selected.author_account_id }}
        </p>
        <p>修改理由：{{ selected.reason }}</p>
      </template>
      <div v-if="url" class="tools">
        <label
          >显示比例<select v-model.number="zoom">
            <option v-for="z in [50, 100, 150, 200]" :key="z" :value="z">{{ z }}%</option>
          </select></label
        >
        <button @click="rotation = (rotation + 1) % 4">旋转 90°</button>
        <button :aria-pressed="measuring" @click="toggleMeasurement">
          {{ measuring ? '退出两点测量' : '两点测量' }}
        </button>
      </div>
      <section v-if="measuring && url" aria-label="线段测量">
        <p>在工作图上依次选取两个端点。也可输入相对坐标：左上角为 (0, 0)，右下角为 (1, 1)。</p>
        <form class="tools" @submit.prevent="enterEndpoint">
          <label>X <input name="x" type="number" min="0" max="1" step="any" required /></label>
          <label>Y <input name="y" type="number" min="0" max="1" step="any" required /></label>
          <button type="submit">{{ endpoints.length === 1 ? '设置终点' : '设置起点' }}</button>
        </form>
        <p v-if="measurement.state.pending" role="status">正在核对坐标与校准…</p>
        <p v-if="measurement.state.error" role="alert">
          {{ failureFeedback(measurement.state.error).message }}
        </p>
        <div v-if="measurement.state.data" aria-live="polite">
          <p>工作图线段 {{ lengthDisplay.format(measurement.state.data.px) }} px</p>
          <template v-if="measurement.state.data.physical">
            <p>
              估算长度 {{ lengthDisplay.format(measurement.state.data.physical.length) }} mm，误差界
              ±{{ lengthDisplay.format(measurement.state.data.physical.error) }} mm
            </p>
            <p>
              同平面标尺校准 {{ measurement.state.data.physical.calibration }} · 拍摄距离
              {{ measurement.state.data.physical.distance }} m · 误差依据
              {{ measurement.state.data.physical.assessment }}
            </p>
            <details>
              <summary>校准文件摘要</summary>
              <code>{{ measurement.state.data.physical.calibrationHash }}</code>
            </details>
          </template>
          <p v-else>仅像素量：{{ measurement.state.data.reasons.join('；') }}。</p>
          <button
            v-if="writable && csrf && !recorded"
            type="button"
            :disabled="busy"
            @click="keepMeasurement"
          >
            确认测量并保存到复核证据
          </button>
          <p v-if="recorded">已保存测量记录 {{ recorded }}，采用本次复核的新报告可读取该记录。</p>
        </div>
      </section>
      <div v-if="url" class="viewport">
        <svg
          :viewBox="frame"
          :style="{ width: zoom + '%' }"
          aria-label="证据图与标注"
          @click="draw"
        >
          <g ref="layer" :transform="transform">
            <image :href="url" :width="image.width" :height="image.height" />
            <g v-if="measuring" stroke="#18a8ed" fill="#18a8ed" pointer-events="none">
              <line
                v-if="endpoints.length === 2"
                :x1="endpoints[0][0] * image.width"
                :y1="endpoints[0][1] * image.height"
                :x2="endpoints[1][0] * image.width"
                :y2="endpoints[1][1] * image.height"
                stroke-width="2"
                vector-effect="non-scaling-stroke"
              />
              <circle
                v-for="(p, i) in endpoints"
                :key="i"
                :cx="p[0] * image.width"
                :cy="p[1] * image.height"
                :r="Math.max(image.width, image.height) / 160"
              />
            </g>
            <rect
              v-if="mode === 'rect' && coords.length === 2"
              :x="Math.min(coords[0][0], coords[1][0])"
              :y="Math.min(coords[0][1], coords[1][1])"
              :width="Math.abs(coords[0][0] - coords[1][0])"
              :height="Math.abs(coords[0][1] - coords[1][1])"
              class="mark"
            />
            <polygon
              v-if="mode === 'polygon' && coords.length"
              :points="coords.map((p) => p.join(',')).join(' ')"
              class="mark"
            />
            <circle
              v-for="(p, i) in coords"
              :key="i"
              :cx="p[0]"
              :cy="p[1]"
              :r="Math.max(image.width, image.height) / 180"
              fill="#ffe377"
            />
          </g>
        </svg>
      </div>
      <button v-else :disabled="busy" @click="confirmLeave() && load()">重新读取影像</button>
      <fieldset v-if="writable && !isOld" :disabled="frozen">
        <legend>编辑标注</legend>
        <label
          >形状<select v-model="mode" @change="editPoints('reset')">
            <option value="rect">矩形框</option>
            <option value="polygon">多边形区域</option>
          </select></label
        >
        <p>
          {{ mode === 'rect' ? '在图上选择两个对角。' : '沿区域边界依次选取顶点。' }}也可填写 0 到 1
          的相对坐标。
        </p>
        <div v-for="(p, i) in points" :key="i" class="tools">
          <label
            >X{{ i + 1
            }}<input
              v-model.number="p[0]"
              type="number"
              step="0.001"
              min="0"
              max="1"
              @input="hasInput = true"
          /></label>
          <label
            >Y{{ i + 1
            }}<input
              v-model.number="p[1]"
              type="number"
              step="0.001"
              min="0"
              max="1"
              @input="hasInput = true"
          /></label>
        </div>
        <div class="tools">
          <button
            :disabled="points.length >= (mode === 'rect' ? 2 : 256)"
            @click="editPoints('append')"
          >
            添加坐标点</button
          ><button :disabled="!points.length" @click="editPoints('remove')">撤回末点</button>
        </div>
        <label>标注名称<input v-model="label" maxlength="200" @input="hasInput = true" /></label
        ><label>修改理由<input v-model="reason" maxlength="2000" @input="hasInput = true" /></label>
        <button @click="save">保存为新版本</button>
      </fieldset>
      <button v-if="pending" :disabled="busy || !url" @click="save">使用原请求重试保存</button>
    </template>
  </section>
</template>
<style scoped>
.ct-annotation {
  display: grid;
  gap: 0.65rem;
  max-width: 100%;
  min-width: 0;
}
header,
.tools {
  display: flex;
  align-items: center;
  gap: 0.7rem;
  flex-wrap: wrap;
}
header {
  justify-content: space-between;
}
fieldset {
  display: grid;
  gap: 0.55rem;
  min-width: 0;
}
label {
  display: grid;
  gap: 0.25rem;
}
.viewport {
  overflow: auto;
  background: #252723;
  max-height: 65vh;
}
.viewport svg {
  height: auto;
  display: block;
  max-width: none;
  touch-action: pan-x pan-y;
}
.mark {
  fill: #ffdc7526;
  stroke: #ffda65;
  stroke-width: 2;
  vector-effect: non-scaling-stroke;
}
.tools input {
  width: 7em;
}
button {
  justify-self: start;
}
p,
h3 {
  margin: 0;
}
</style>
