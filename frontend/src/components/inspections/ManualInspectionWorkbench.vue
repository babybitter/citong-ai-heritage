<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import type { Inspection } from '../../services/inspections.ts'
import type { Asset } from '../../services/assets.ts'
import type { CaptureForm, DraftPhoto } from '../../domain/capture-draft.ts'
import {
  bindingFiles,
  createCommandRetry,
  roleNames,
  submissionProgress,
} from '../../domain/inspection-workbench.ts'
import type { EvidenceRole, SavedObservation } from '../../domain/inspection-workbench.ts'
import { workbenchApi } from '../../services/workbench.ts'
import type { SupplementRequirement } from '../../services/workbench.ts'
import { ApiFailure, failureFeedback } from '../../services/transport.ts'

const props = defineProps<{
  inspection: Inspection
  points: Asset[]
  point: Asset
  photos: DraftPhoto[]
  captureForm: CaptureForm
  csrf: string | null
  writable: boolean
  assigned: boolean
  uploading: boolean
  pendingElsewhere: (choices: Record<string, SavedObservation | undefined>) => boolean
}>()
const emit = defineEmits<{
  restricted: [error: ApiFailure]
  submitted: []
  refreshTask: []
}>()
const records = shallowRef<SavedObservation[]>([])
const requirements = shallowRef<SupplementRequirement[]>([])
const choices = reactive<Record<string, string>>({})
const roles = reactive<Record<string, EvidenceRole | ''>>({})
const busy = ref(false),
  loaded = ref(false),
  notice = ref(''),
  editId = ref('')
const error = shallowRef<unknown>(null),
  uncertain = shallowRef<(() => Promise<void>) | null>(null),
  submitReason = ref('')
const errors = reactive<Record<string, string>>({})
const retry = createCommandRetry()
let owner: AbortController | null = null
const blank = () => ({
  code: '',
  description: '',
  limitations: '',
  observedAt: '',
  certainty: 'unknown' as SavedObservation['time_certainty'],
  reason: '',
})
const form = reactive(blank())
const baseline = ref(''),
  editVersion = ref('')
const textDirty = computed(() => JSON.stringify(form) !== baseline.value)
const selected = computed(() =>
  records.value.find((record) => record.observation_id === editId.value),
)
const pointRecords = computed(() =>
  records.value.filter(
    (row) => row.point_id === props.point.asset_id && row.point_version === props.point.version,
  ),
)
const progress = computed(() => submissionProgress(props.inspection, records.value, choices))
const readyCount = computed(() => progress.value.filter((row) => row.item).length)
const locked = computed(
  () => busy.value || props.uploading || !loaded.value || !props.writable || !!uncertain.value,
)
const displayError = computed(() =>
  error.value instanceof ApiFailure
    ? failureFeedback(error.value).message
    : error.value instanceof Error
      ? error.value.message
      : '',
)
const liveFiles = computed(
  () => new Map(selected.value?.files.map((file) => [file.file_id, file]) ?? []),
)
const rolesDirty = computed(() =>
  props.photos.some((photo) => {
    const confirmed = photo.attempt?.result
    return (
      confirmed &&
      roles[photo.id] &&
      roles[photo.id] !== liveFiles.value.get(confirmed.file_id)?.role
    )
  }),
)
const dirty = computed(() => textDirty.value || rolesDirty.value)
function pick(record?: SavedObservation, resetRoles = true) {
  editId.value = record?.observation_id ?? ''
  editVersion.value = record?.version ?? ''
  Object.assign(
    form,
    record
      ? {
          code: record.code,
          description: record.description,
          limitations: record.limitations,
          observedAt: record.observed_at ?? '',
          certainty: record.time_certainty,
          reason: '',
        }
      : blank(),
  )
  baseline.value = JSON.stringify(form)
  for (const key of Object.keys(errors)) delete errors[key]
  if (resetRoles) for (const key of Object.keys(roles)) delete roles[key]
}
function guard() {
  if (busy.value) {
    notice.value = '请先核对当前操作结果。'
    return false
  }
  if (
    uncertain.value &&
    !window.confirm('上次请求结果尚未确认。离开后请重新读取任务和已保存观察，确定离开吗？')
  )
    return false
  return !dirty.value || window.confirm('观察文字或图片用途尚未保存，确定舍弃改动并离开吗？')
}
defineExpose({ guard, busy, dirty })
function selectRecord(event: Event) {
  const select = event.target as HTMLSelectElement
  if (!guard()) {
    select.value = editId.value
    return
  }
  pick(pointRecords.value.find((row) => row.observation_id === select.value))
  notice.value = ''
}
function useCaptureText() {
  form.description = props.captureForm.observation
  form.limitations = props.captureForm.limitations
}
watch(
  () => [props.point.asset_id, props.point.version],
  () => {
    pick(pointRecords.value[0])
    notice.value = ''
    error.value = null
    retry.clear()
    uncertain.value = null
  },
  { immediate: true, flush: 'sync' },
)
function setFailure(failure: unknown) {
  error.value = failure
  if (failure instanceof ApiFailure && [401, 403, 404].includes(failure.status)) {
    records.value = []
    loaded.value = false
    pick()
    emit('restricted', failure)
  }
}
async function reload() {
  if (busy.value || uncertain.value) return
  const request = new AbortController()
  owner = request
  busy.value = true
  error.value = null
  try {
    requirements.value = []
    const [rows, requested] = await Promise.all([
      workbenchApi.list(props.inspection.project_id, props.inspection.id, request.signal),
      props.assigned && props.inspection.state === 'needs_supplement'
        ? workbenchApi.supplementRequirements(props.inspection, request.signal)
        : [],
    ])
    if (request.signal.aborted) return
    if (
      rows.some(
        (row) =>
          row.execution_version !== props.inspection.version ||
          row.execution_state !== props.inspection.state,
      )
    )
      throw new ApiFailure(409)
    records.value = rows
    requirements.value = requested
    loaded.value = true
    if (!dirty.value) pick(selected.value ?? pointRecords.value[0])
    else if (selected.value?.version !== editVersion.value && editId.value)
      notice.value = '服务端已有新版本，当前输入已保留，请核对后重新选择记录。'
  } catch (failure) {
    if (!request.signal.aborted) {
      loaded.value = false
      setFailure(failure)
    }
  } finally {
    if (owner === request) {
      busy.value = false
      owner = null
    }
  }
}
onMounted(reload)
onBeforeUnmount(() => {
  owner?.abort()
  owner = null
})

async function mutate<T>(
  action: string,
  target: string,
  body: unknown,
  run: (csrf: string, key: string, signal: AbortSignal) => Promise<T>,
  accept: (result: T) => void,
) {
  if (busy.value || props.uploading || !props.csrf || !props.writable || !loaded.value) return
  const request = new AbortController()
  owner = request
  busy.value = true
  notice.value = ''
  error.value = null
  try {
    const key = retry.key(action, target, body)
    const result = await run(props.csrf, key, request.signal)
    if (request.signal.aborted) return
    retry.clear()
    uncertain.value = null
    accept(result)
  } catch (failure) {
    if (request.signal.aborted) return
    if (
      failure instanceof ApiFailure &&
      (failure.status === 0 || failure.status >= 500 || failure.status === 429)
    ) {
      uncertain.value = () => mutate(action, target, body, run, accept)
      notice.value = '服务端结果尚未确认，请使用原请求重试。'
    } else {
      retry.clear()
      uncertain.value = null
    }
    setFailure(failure)
  } finally {
    if (owner === request) {
      busy.value = false
      owner = null
    }
  }
}
function acceptObservation(record: SavedObservation, resetRoles = false) {
  const index = records.value.findIndex((row) => row.observation_id === record.observation_id)
  records.value =
    index < 0
      ? [...records.value, record]
      : records.value.map((row, i) => (i === index ? record : row))
  choices[record.point_id] = record.observation_id
  pick(record, resetRoles)
  notice.value = `已保存观察 ${record.code} · v${record.version}。`
}
function save() {
  for (const key of Object.keys(errors)) delete errors[key]
  if (!editId.value && !/^[A-Z0-9][A-Z0-9_-]{1,63}$/.test(form.code))
    errors.code = '请填写 2 至 64 个大写字母、数字、短横线或下划线，以字母或数字开头。'
  if (!form.description.trim()) errors.description = '请填写观察描述。'
  if (!form.limitations.trim()) errors.limitations = '请填写本次观察的限制。'
  if (!form.reason.trim()) errors.reason = '请填写本次记录或修订的原因。'
  if (
    form.certainty !== 'unknown' &&
    (!form.observedAt ||
      !/(Z|[+-]\d{2}:\d{2})$/i.test(form.observedAt) ||
      !Number.isFinite(Date.parse(form.observedAt)))
  )
    errors.observedAt = '请填写含时区的有效观察时间。'
  if (Object.keys(errors).length) return
  const inspection = props.inspection,
    point = props.point
  const fields = {
    expected_execution_version: inspection.version,
    description: form.description.trim(),
    limitations: form.limitations.trim(),
    reason: form.reason.trim(),
    observed_at: form.certainty === 'unknown' ? null : form.observedAt,
    time_certainty: form.certainty,
  }
  if (editId.value) {
    const id = editId.value,
      body = { ...fields, expected_version: editVersion.value }
    return mutate(
      'save',
      id,
      body,
      (csrf, key, signal) =>
        workbenchApi.revise(inspection.project_id, inspection.id, id, body, csrf, key, signal),
      acceptObservation,
    )
  }
  const body = {
    ...fields,
    code: form.code.trim(),
    point_id: point.asset_id,
    point_version: point.version,
  }
  return mutate(
    'save',
    inspection.id,
    body,
    (csrf, key, signal) =>
      workbenchApi.create(inspection.project_id, inspection.id, body, csrf, key, signal),
    acceptObservation,
  )
}
function bind() {
  const obs = selected.value,
    inspection = props.inspection
  if (!obs || !props.photos.length) return
  if (textDirty.value) {
    error.value = new Error('请先保存观察文字改动，再绑定证据。')
    return
  }
  try {
    const body = {
      expected_execution_version: inspection.version,
      expected_version: obs.version,
      files: bindingFiles(obs, props.photos, roles),
      reason: '人工选择图片及证据用途',
    }
    return mutate(
      'bind',
      obs.observation_id,
      body,
      (csrf, key, signal) =>
        workbenchApi.bind(
          inspection.project_id,
          inspection.id,
          obs.observation_id,
          body,
          csrf,
          key,
          signal,
        ),
      (record) => acceptObservation(record, true),
    )
  } catch (failure) {
    setFailure(failure)
  }
}
const chosenRecords = computed(() =>
  Object.fromEntries(progress.value.map((row) => [row.point.asset_id, row.selected])),
)
function submit() {
  if (dirty.value) {
    error.value = new Error('请先保存观察文字和证据用途的改动。')
    return
  }
  if (props.pendingElsewhere(chosenRecords.value)) {
    error.value = new Error(
      '仍有已选择的图片未成功接收或未绑定至拟提交的观察，请返回对应点位完成接收、绑定或移除选择。',
    )
    return
  }
  if (!submitReason.value.trim()) {
    errors.submitReason = '请填写提交说明。'
    return
  }
  delete errors.submitReason
  const items = progress.value.flatMap((row) => (row.item ? [row.item] : []))
  if (items.length !== props.inspection.points.length) return
  const inspection = props.inspection,
    reason = submitReason.value.trim()
  const complete = () => {
    emit('submitted')
  }
  if (inspection.state === 'needs_supplement') {
    const body = { expected_execution_version: inspection.version, items, reason }
    return mutate(
      'submit',
      inspection.id,
      body,
      (csrf, key, signal) =>
        workbenchApi.resubmit(inspection.project_id, inspection.id, body, csrf, key, signal),
      complete,
    )
  }
  const body = { expected_version: inspection.version, items, reason }
  return mutate(
    'submit',
    inspection.id,
    body,
    (csrf, key, signal) =>
      workbenchApi.submit(inspection.project_id, inspection.id, body, csrf, key, signal),
    complete,
  )
}
</script>

<template>
  <section class="ct-workbench" aria-labelledby="wb-title">
    <header>
      <h2 id="wb-title" tabindex="-1">人工巡检工作台</h2>
      <button type="button" :disabled="busy || !!uncertain" @click="reload">重新读取观察</button>
    </header>
    <p v-if="inspection.state === 'needs_supplement'">退回说明：{{ inspection.reason }}</p>
    <section v-if="assigned && inspection.state === 'needs_supplement' && requirements.length">
      <h3>补拍与补证要求</h3>
      <ul>
        <li v-for="(item, index) in requirements" :key="index">
          <strong>{{
            item.point_id ? points.find((p) => p.asset_id === item.point_id)?.name : '整项巡检'
          }}</strong>
          {{ item.requirement }}
        </li>
      </ul>
    </section>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="error" role="alert">
      {{ displayError }}
      <span v-if="error instanceof ApiFailure && error.requestId"
        >请求编号 {{ error.requestId }}</span
      ><span v-if="error instanceof ApiFailure && error.fields.length">
        涉及字段 {{ error.fields.join('、') }}</span
      >
    </p>
    <button
      v-if="error instanceof ApiFailure && error.status === 409"
      type="button"
      :disabled="busy"
      @click="emit('refreshTask')"
    >
      重新读取任务与观察
    </button>
    <button v-if="uncertain" type="button" :disabled="busy" @click="uncertain?.()">
      用原请求核对并重试
    </button>
    <p v-if="!loaded && busy" role="status">正在读取服务端观察…</p>
    <template v-if="loaded">
      <h3>{{ point.name }}的观察记录</h3>
      <label
        >选择记录<select :value="editId" :disabled="busy || !!uncertain" @change="selectRecord">
          <option value="">{{ writable ? '新建观察' : '选择已保存的观察' }}</option>
          <option v-for="row in pointRecords" :key="row.observation_id" :value="row.observation_id">
            {{ row.code }} · v{{ row.version }}
          </option>
        </select></label
      >
      <form v-if="writable" @submit.prevent="save" novalidate>
        <fieldset :disabled="locked">
          <legend>{{ editId ? '修订已保存的观察' : '新建观察' }}</legend>
          <label
            >观察编码<input v-model="form.code" maxlength="64" :readonly="!!editId" required
          /></label>
          <p v-if="errors.code" role="alert">{{ errors.code }}</p>
          <button
            v-if="captureForm.observation || captureForm.limitations"
            type="button"
            @click="useCaptureText"
          >
            采用采集区的观察文字
          </button>
          <label>观察描述<textarea v-model="form.description" maxlength="4000" required /></label>
          <p v-if="errors.description" role="alert">{{ errors.description }}</p>
          <label>观察限制<textarea v-model="form.limitations" maxlength="2000" required /></label>
          <p v-if="errors.limitations" role="alert">{{ errors.limitations }}</p>
          <label
            >观察时间依据<select v-model="form.certainty">
              <option value="unknown">时间未知</option>
              <option value="known">时间已知</option>
              <option value="estimated">估计时间</option>
            </select></label
          >
          <label v-if="form.certainty !== 'unknown'"
            >观察时间（含时区）<input
              v-model="form.observedAt"
              placeholder="2026-12-04T09:30:00+08:00"
          /></label>
          <p v-if="errors.observedAt" role="alert">{{ errors.observedAt }}</p>
          <label>记录或修订原因<input v-model="form.reason" maxlength="2000" required /></label>
          <p v-if="errors.reason" role="alert">{{ errors.reason }}</p>
          <button type="submit">保存观察到服务器</button>
        </fieldset>
      </form>
      <template v-if="selected">
        <p v-if="!writable">{{ selected.description }} · 观察限制：{{ selected.limitations }}</p>
        <p>
          已保存 {{ selected.code }} · v{{ selected.version }} · 已绑定
          {{ selected.files.length }} 张图片
        </p>
        <ul v-if="selected.files.length">
          <li v-for="file in selected.files" :key="file.file_id">
            {{ roleNames[file.role] }} · {{ file.file_id }}
          </li>
        </ul>
        <p v-if="selected.missing_roles.length">
          服务端列出的缺项：{{ selected.missing_roles.map((role) => roleNames[role]).join('、') }}
        </p>
        <fieldset v-if="writable && photos.length" :disabled="locked">
          <legend>绑定当前点位的图片</legend>
          <div v-for="photo in photos" :key="photo.id">
            <label v-if="photo.attempt?.result"
              >{{ photo.file.name }}
              <select
                :value="roles[photo.id] || liveFiles.get(photo.attempt.result.file_id)?.role || ''"
                @change="
                  roles[photo.id] = ($event.target as HTMLSelectElement).value as EvidenceRole
                "
              >
                <option value="">请选择证据用途</option>
                <option v-for="(label, role) in roleNames" :key="role" :value="role">
                  {{ label }}
                </option>
              </select>
            </label>
            <p v-else>{{ photo.file.name }} · 尚未确认接收</p>
          </div>
          <button type="button" @click="bind">保存证据关联</button>
        </fieldset>
      </template>
      <h3>任务提交核对</h3>
      <p>
        本次读取 {{ records.length }} 条观察，{{ readyCount }} /
        {{ inspection.points.length }} 个点位已有可提交的观察和完整证据。
      </p>
      <ul class="ct-coverage">
        <li v-for="row in progress" :key="row.point.asset_id">
          <strong>{{
            points.find((p) => p.asset_id === row.point.asset_id)?.name || row.point.asset_id
          }}</strong>
          <label v-if="row.candidates.length > 1"
            >用于提交的观察<select
              :value="row.selected?.observation_id ?? ''"
              :disabled="locked"
              @change="choices[row.point.asset_id] = ($event.target as HTMLSelectElement).value"
            >
              <option value="">请选择</option>
              <option
                v-for="option in row.candidates"
                :key="option.observation_id"
                :value="option.observation_id"
              >
                {{ option.code }} · v{{ option.version }}
              </option>
            </select></label
          >
          <span>{{
            row.item
              ? '证据齐备'
              : !row.candidates.length
                ? '尚无已保存观察'
                : !row.selected
                  ? '请选择提交记录'
                  : row.selected.missing_roles.length
                    ? '缺少' + row.selected.missing_roles.map((r) => roleNames[r]).join('、')
                    : '当前记录不符合提交条件'
          }}</span>
        </li>
      </ul>
      <form v-if="writable" @submit.prevent="submit">
        <fieldset :disabled="locked">
          <legend>提交复核</legend>
          <label>提交说明<input v-model="submitReason" maxlength="2000" required /></label>
          <p v-if="errors.submitReason" role="alert">{{ errors.submitReason }}</p>
          <button type="submit" :disabled="readyCount !== inspection.points.length">
            {{ inspection.state === 'needs_supplement' ? '重新提交补证' : '提交人工巡检' }}
          </button>
        </fieldset>
      </form>
    </template>
  </section>
</template>

<style scoped>
.ct-workbench {
  display: grid;
  gap: 0.8rem;
  border: 1px solid var(--ct-border);
  border-radius: 12px;
  padding: clamp(14px, 3vw, 24px);
  background: var(--ct-surface);
  overflow-wrap: anywhere;
}
header,
.ct-coverage li {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 0.8rem;
  flex-wrap: wrap;
}
h2,
h3,
p {
  margin: 0;
}
fieldset {
  min-width: 0;
  display: grid;
  gap: 0.65rem;
  border: 1px solid var(--ct-border);
  border-radius: 8px;
  padding: 0.8rem;
}
label {
  display: grid;
  gap: 0.25rem;
}
input,
textarea,
select {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  padding: 0.5rem;
  font: inherit;
}
textarea {
  min-height: 4rem;
  resize: vertical;
}
button {
  justify-self: start;
  padding: 0.55rem 0.9rem;
}
.ct-coverage {
  display: grid;
  gap: 0.5rem;
  padding: 0;
}
.ct-coverage li {
  padding-block: 0.45rem;
  border-bottom: 1px solid var(--ct-border);
}
[role='alert'] {
  color: var(--ct-danger, #963c36);
}
</style>
