<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ClipboardList, ArrowLeft, Camera, MapPin } from '@lucide/vue'
import { workspace } from '../state/workspace.ts'
import { inspectionApi, inspectionStates } from '../services/inspections.ts'
import type { Inspection, InspectionPlan } from '../services/inspections.ts'
import { assetApi } from '../services/assets.ts'
import type { Asset } from '../services/assets.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
import { createCursorPager, createLatestResource } from '../domain/async-resource.ts'
import { registerNavigationGuard } from '../domain/navigation-guard.ts'
import {
  captureDrafts,
  captureDraftKey,
  captureScopeKey,
  emptyCaptureForm,
  DRAFT_TTL_MS,
} from '../domain/capture-draft.ts'
import type { CaptureScope, DraftPhoto } from '../domain/capture-draft.ts'
import {
  createUploadAttempt,
  photoDigest,
  runUpload,
  validatePhoto,
  MAX_PHOTOS,
  MAX_SELECTION_BYTES,
  canCorrectUpload,
} from '../domain/capture-upload.ts'
import type { UploadInput } from '../services/uploads.ts'
import { readIngestion, ingestionHintLabels } from '../services/image-ingestion.ts'
import CapabilityState from '../components/shared/CapabilityState.vue'
import CapturePanel from '../components/shared/CapturePanel.vue'
import FormField from '../components/shared/FormField.vue'
import StatusTag from '../components/shared/StatusTag.vue'
import ManualInspectionWorkbench from '../components/inspections/ManualInspectionWorkbench.vue'
import LocalDictation from '../components/inspections/LocalDictation.vue'
import { extensions } from '../domain/optional-extensions.ts'
import VideoEvidenceExtension from '../components/inspections/VideoEvidenceExtension.vue'
import type { SavedObservation } from '../domain/inspection-workbench.ts'

const route = useRoute(),
  router = useRouter()
const scope = computed<CaptureScope | null>(() => {
  const state = workspace.state
  return state.sessionState === 'authenticated' &&
    state.context === 'ready' &&
    state.account &&
    state.capabilities
    ? {
        accountId: state.account.id,
        actorId: state.account.actor_subject_id,
        projectId: state.capabilities.project.id,
        authorizationVersion: state.capabilities.authorization_version,
      }
    : null
})
const scopeKey = computed(() => (scope.value ? captureScopeKey(scope.value) : ''))
const pager = createCursorPager(
  (project, cursor, signal) => inspectionApi.list(project, cursor, signal),
  (row) => row.id,
)
const detail = createLatestResource<{
  inspection: Inspection
  plan: InspectionPlan
  points: Asset[]
}>()
const assigneeFilter = ref('mine'),
  stateFilter = ref('all')
const visible = computed(
  () =>
    pager.state.data?.items.filter(
      (row) =>
        (assigneeFilter.value === 'all' || row.assignee_account_id === scope.value?.accountId) &&
        (stateFilter.value === 'all' || row.state === stateFilter.value),
    ) ?? [],
)
const selectedPointId = ref('')
const point = computed(
  () => detail.state.data?.points.find((item) => item.asset_id === selectedPointId.value) ?? null,
)
const execution = computed(() => detail.state.data?.inspection ?? null)
const workbench = ref<InstanceType<typeof ManualInspectionWorkbench> | null>(null)
const isDetail = computed(() => typeof route.params.inspectionId === 'string')
const canCapture = computed(
  () =>
    !!scope.value &&
    !!point.value &&
    !!execution.value &&
    detail.state.status === 'ready' &&
    !detail.state.pending &&
    !workspace.state.revalidating &&
    ['draft', 'needs_supplement'].includes(execution.value.state) &&
    execution.value.assignee_account_id === scope.value.accountId &&
    execution.value.assignee_actor_id === scope.value.actorId,
)
const form = reactive(emptyCaptureForm())
const photos = shallowRef<DraftPhoto[]>([])
const previews = shallowRef<Record<string, string>>({})
const busy = ref(false),
  notice = ref(''),
  error = shallowRef<unknown>(null)
const savedUntil = ref(0)
const openedAt = ref(Date.now()),
  clock = ref(Date.now())
const fieldErrors = reactive<Record<string, string>>({})
function pendingSelection(choices: Record<string, SavedObservation | undefined>) {
  const current = execution.value,
    identity = scope.value
  if (!current || !identity) return true
  return current.points.some((target) => {
    const draftKey = captureDraftKey(
      identity,
      current.id,
      current.version,
      target.asset_id,
      target.asset_version,
    )
    const selected =
      target.asset_id === point.value?.asset_id
        ? photos.value
        : (captureDrafts.read(draftKey)?.photos ?? [])
    return selected.some((photo) => {
      const result = photo.attempt?.result
      return (
        !result ||
        !choices[target.asset_id]?.files.some(
          (file) => file.file_id === result.file_id && file.capture_id === result.capture_id,
        )
      )
    })
  })
}
async function afterSubmission() {
  if (scope.value && execution.value) {
    for (const target of execution.value.points)
      captureDrafts.remove(
        captureDraftKey(
          scope.value,
          execution.value.id,
          execution.value.version,
          target.asset_id,
          target.asset_version,
        ),
      )
  }
  clearForm()
  notice.value = '服务端已确认提交，正在重新读取巡检任务。'
  await read()
}
function openWorkbench() {
  const heading = document.getElementById('wb-title')
  heading?.focus()
  heading?.scrollIntoView({ block: 'start' })
}
const metadataLocked = computed(() => photos.value.some((photo) => photo.attempt !== null))
const captureFields = [
  { key: 'privacyReference', label: '隐私处理记录编号' },
  { key: 'authorizationReference', label: '采集与使用许可记录编号' },
  { key: 'retentionReference', label: '保存期限依据编号' },
] as const
let uploadRequest: AbortController | null = null
let expiryTimer: ReturnType<typeof setInterval> | undefined
let generation = 0
const fingerprint = () =>
  JSON.stringify({
    form,
    photos: photos.value.map((photo) => [
      photo.id,
      photo.attempt?.phase,
      photo.attempt?.result?.capture_id ?? null,
    ]),
  })
const hasContent = computed(
  () =>
    photos.value.length > 0 ||
    Object.entries(form).some(
      ([key, value]) => value !== emptyCaptureForm()[key as keyof typeof form],
    ),
)
const savedFingerprint = ref(fingerprint())
const dirty = computed(() => fingerprint() !== savedFingerprint.value)
const key = computed(() =>
  scope.value && execution.value && point.value
    ? captureDraftKey(
        scope.value,
        execution.value.id,
        execution.value.version,
        point.value.asset_id,
        point.value.version,
      )
    : '',
)
const loadState = computed(() => (isDetail.value ? detail.state : pager.state))
const loadFeedback = computed(() =>
  loadState.value.error ? failureFeedback(loadState.value.error) : null,
)
const feedback = computed(() => (error.value ? failureFeedback(error.value) : null))
const captureItems = computed(() =>
  photos.value.map((photo) => ({
    id: photo.id,
    name: photo.file.name,
    state:
      photo.attempt?.phase === 'received'
        ? ('received' as const)
        : photo.attempt?.phase === 'uploading'
          ? ('uploading' as const)
          : photo.attempt
            ? ('failed' as const)
            : ('selected' as const),
    evidenceId: photo.attempt?.result?.file_id,
    retryable: !!photo.attempt && !photo.attempt.result,
    message: photo.attempt?.error
      ? failureFeedback(photo.attempt.error).message
      : photo.attempt?.message,
  })),
)
const stateLabels: Record<Inspection['state'], string> = {
  draft: '待采集',
  submitted: '已提交',
  awaiting_review: '待复核',
  needs_supplement: '待补充',
  cancelled: '已取消',
}
function time(value: string) {
  return new Date(value).toLocaleString('zh-CN', { hour12: false })
}
function releasePreviews() {
  for (const url of Object.values(previews.value)) URL.revokeObjectURL(url)
  previews.value = {}
}
function clearForm() {
  generation++
  uploadRequest?.abort()
  uploadRequest = null
  busy.value = false
  releasePreviews()
  photos.value = []
  Object.assign(form, emptyCaptureForm())
  savedFingerprint.value = fingerprint()
  savedUntil.value = 0
  error.value = null
  for (const name of Object.keys(fieldErrors)) delete fieldErrors[name]
  openedAt.value = Date.now()
}
function restore() {
  clearForm()
  const saved = key.value ? captureDrafts.read(key.value) : null
  if (saved) {
    Object.assign(form, saved.form)
    photos.value = saved.photos
    savedUntil.value = saved.expiresAt
    openedAt.value = saved.expiresAt - DRAFT_TTL_MS
    previews.value = Object.fromEntries(
      saved.photos.map((photo) => [photo.id, URL.createObjectURL(photo.file)]),
    )
    savedFingerprint.value = fingerprint()
    notice.value = '已恢复当前标签页暂存的草稿。'
  }
}
function restricted(failure: unknown) {
  if (!(failure instanceof ApiFailure) || ![401, 403, 404].includes(failure.status)) return
  generation++
  captureDrafts.clear()
  clearForm()
  detail.cancel(true)
  pager.reset('')
  detail.state.status = 'denied'
  pager.state.status = 'denied'
  if (failure.status === 401) {
    workspace.invalidateSession('会话已失效，当前采集照片与草稿已清除，请重新登录。')
    void router.replace({
      name: 'login',
      query: { returnToKey: 'inspections', projectId: String(route.params.projectId) },
    })
  }
}
async function read() {
  const current = scope.value
  if (!current) return
  if (!workspace.state.capabilities?.navigation_keys.includes('inspections')) {
    detail.state.status = 'denied'
    pager.state.status = 'denied'
    return
  }
  if (!isDetail.value) {
    const accepted = await pager.next()
    if (!accepted) restricted(pager.state.error)
    return
  }
  const accepted = await detail.load(async (signal) => {
    const inspection = await inspectionApi.detail(
      current.projectId,
      String(route.params.inspectionId),
      signal,
    )
    const [plan, points] = await Promise.all([
      inspectionApi.plan(current.projectId, inspection.plan_id, inspection.plan_version, signal),
      Promise.all(
        inspection.points.map((item) =>
          assetApi.detail(current.projectId, item.asset_id, item.asset_version, signal),
        ),
      ),
    ])
    if (
      JSON.stringify(inspection.points) !== JSON.stringify(plan.points) ||
      points.some((item) => item.kind !== 'point')
    )
      throw new ApiFailure(0, 'invalid-response')
    return { inspection, plan, points }
  })
  if (!accepted) {
    restricted(detail.state.error)
    return
  }
  if (!detail.state.data?.points.some((item) => item.asset_id === selectedPointId.value))
    selectedPointId.value = detail.state.data?.points[0]?.asset_id ?? ''
  restore()
}
watch(
  () => [scopeKey.value, route.params.inspectionId] as const,
  () => {
    generation++
    clearForm()
    detail.cancel(true)
    pager.reset('')
    selectedPointId.value = ''
    notice.value = ''
    if (scope.value) {
      captureDrafts.bind(scopeKey.value)
      pager.reset(scope.value.projectId)
      void read()
    }
  },
  { immediate: true, flush: 'sync' },
)
function guard() {
  if (!scope.value) return true
  if (workbench.value && !workbench.value.guard()) return false
  if (busy.value) {
    notice.value = '正在处理图片，请等待结果或停止当前请求后再离开。'
    return false
  }
  return (
    !dirty.value ||
    window.confirm(
      '当前改动尚未暂存。离开将舍弃这些改动；已暂存草稿仅保留在当前标签页。确定离开吗？',
    )
  )
}
const unregister = registerNavigationGuard(
  guard,
  () => dirty.value || busy.value || !!workbench.value?.dirty || !!workbench.value?.busy,
)
async function openTask(inspectionId?: string) {
  await router.push({
    name: inspectionId ? 'inspection-detail' : 'project-inspections',
    params: {
      projectId: String(route.params.projectId),
      ...(inspectionId ? { inspectionId } : {}),
    },
  })
}
function switchPoint(event: Event) {
  const input = event.target as HTMLSelectElement
  if (!guard()) {
    input.value = selectedPointId.value
    return
  }
  selectedPointId.value = input.value
  notice.value = ''
  restore()
}
function selectPhotos(files: File[]) {
  if (!canCapture.value || busy.value) return
  error.value = null
  const messages: string[] = []
  const next = [...photos.value]
  for (const file of files) {
    const invalid = validatePhoto(file)
    if (invalid) {
      messages.push(`${file.name}：${invalid}`)
      continue
    }
    if (next.length >= MAX_PHOTOS) {
      messages.push('每个点位本次最多选择 5 张图片。')
      break
    }
    if (next.reduce((sum, photo) => sum + photo.file.size, 0) + file.size > MAX_SELECTION_BYTES) {
      messages.push('本次选择图片总量不能超过 40 MiB。')
      continue
    }
    const photo = { id: crypto.randomUUID(), file, attempt: null }
    next.push(photo)
    previews.value = { ...previews.value, [photo.id]: URL.createObjectURL(file) }
  }
  photos.value = next
  notice.value = messages.join(' ') || '已选择图片，尚未上传。'
}
function camera(event: Event) {
  const input = event.target as HTMLInputElement
  selectPhotos(Array.from(input.files ?? []))
  input.value = ''
}
function removePhoto(photo: DraftPhoto) {
  if (busy.value) return
  if (
    photo.attempt &&
    !photo.attempt.result &&
    !window.confirm(
      '该图片可能已被服务端接收。移除只清除当前页面选择，不能撤销服务端操作；需要核对时请先重试。仍要移除吗？',
    )
  )
    return
  URL.revokeObjectURL(previews.value[photo.id])
  const next = { ...previews.value }
  delete next[photo.id]
  previews.value = next
  photos.value = photos.value.filter((item) => item.id !== photo.id)
}
function correctPhoto(photo: DraftPhoto) {
  if (busy.value || !photo.attempt || !canCorrectUpload(photo.attempt)) return
  photo.attempt = null
  photos.value = [...photos.value]
  notice.value = '上次初始化请求已明确被拒绝，可修正采集信息后重新准备。'
  error.value = null
}
function validate() {
  for (const name of Object.keys(fieldErrors)) delete fieldErrors[name]
  for (const [name, label, max] of [
    ['material', '材质说明', 200],
    ['observation', '观察说明', 2000],
    ['limitations', '观察或采集限制', 2000],
    ...captureFields.map((field) => [field.key, field.label, 256]),
  ] as [string, string, number][]) {
    const value = form[name as keyof typeof form]
    if (!value.trim()) fieldErrors[name] = `请填写${label}。`
    else if (value.length > max) fieldErrors[name] = `${label}不能超过 ${max} 字。`
  }
  if (form.capturedAt && !Number.isFinite(Date.parse(form.capturedAt)))
    fieldErrors.capturedAt = '请填写有效的拍摄日期与时间。'
  return Object.keys(fieldErrors).length === 0
}
function saveDraft() {
  if (!canCapture.value || busy.value || !key.value) return
  try {
    savedUntil.value = captureDrafts.save(key.value, form, photos.value)
    savedFingerprint.value = fingerprint()
    notice.value = '已暂存本次草稿，仅当前标签页可恢复；刷新或关闭后丢失，30 分钟到期。'
  } catch (failure) {
    notice.value = failure instanceof Error ? failure.message : '暂存未完成，当前输入仍保留。'
  }
}
function discard() {
  if (
    busy.value ||
    !window.confirm('清除当前点位的文字、照片选择和暂存草稿？已接收的服务端图片不会因此删除。')
  )
    return
  if (key.value) captureDrafts.remove(key.value)
  clearForm()
  notice.value = '当前点位草稿已清除。'
}
async function upload(photoId: string) {
  if (!canCapture.value || busy.value || !scope.value || !execution.value || !point.value) return
  const photo = photos.value.find((item) => item.id === photoId)
  if (!photo || photo.attempt?.result) return
  if (!photo.attempt && !validate()) {
    notice.value = '请先补全必填信息。'
    return
  }
  const own = generation,
    currentScope = { ...scope.value },
    currentExecution = execution.value,
    currentPoint = point.value,
    values = { ...form },
    csrf = workspace.state.csrf
  busy.value = true
  error.value = null
  uploadRequest = new AbortController()
  const signal = uploadRequest.signal
  try {
    if (!photo.attempt) {
      const digest = await photoDigest(photo.file)
      signal.throwIfAborted()
      if (own !== generation) return
      const input: UploadInput = {
        context_ref: {
          project_id: currentScope.projectId,
          object_kind: 'inspection',
          object_id: currentExecution.id,
          version: currentExecution.version,
        },
        asset_ref: {
          project_id: currentScope.projectId,
          object_kind: 'point',
          object_id: currentPoint.asset_id,
          version: currentPoint.version,
        },
        expected_sha256: digest,
        byte_length: photo.file.size,
        media_type: photo.file.type as UploadInput['media_type'],
        capture_metadata: {
          captured_at: values.capturedAt ? new Date(values.capturedAt).toISOString() : null,
          capture_time_source: values.capturedAt ? 'manual' : 'unknown',
          time_certainty: values.capturedAt ? values.timeCertainty : 'unknown',
          privacy_reference: values.privacyReference.trim(),
          authorization_reference: values.authorizationReference.trim(),
          retention_basis_reference: values.retentionReference.trim(),
          limitations: values.limitations.trim(),
          quality: {
            sharpness: values.sharpness,
            exposure: values.exposure,
            scale: values.scale,
            note: values.qualityNote.trim() || null,
          },
        },
        reason: '巡检点位图片接收',
      }
      photo.attempt = createUploadAttempt(photo.file, input)
      photos.value = [...photos.value]
    }
    await runUpload(photo.attempt, csrf, signal)
    if (own === generation && photo.attempt.result) {
      photo.ingestion = await readIngestion(currentScope.projectId, photo.attempt.result, signal)
      signal.throwIfAborted()
    }
    if (own === generation) {
      photos.value = [...photos.value]
      notice.value =
        photo.attempt.message || '上传结果尚未确认，输入仍保留。请使用该图片的重试按钮核对。'
    }
  } catch (failure) {
    if (own === generation) {
      error.value = failure
      restricted(failure)
    }
  } finally {
    if (own === generation) {
      busy.value = false
      uploadRequest = null
    }
  }
}
async function retryIngestion(photo: DraftPhoto) {
  if (!scope.value || !photo.attempt?.result || busy.value) return
  const own = generation
  busy.value = true
  error.value = null
  uploadRequest = new AbortController()
  try {
    const result = await readIngestion(
      scope.value.projectId,
      photo.attempt.result,
      uploadRequest.signal,
    )
    if (own === generation) {
      photo.ingestion = result
      photos.value = [...photos.value]
    }
  } catch (failure) {
    if (own === generation) {
      error.value = failure
      restricted(failure)
    }
  } finally {
    if (own === generation) {
      busy.value = false
      uploadRequest = null
    }
  }
}
function stopUpload() {
  uploadRequest?.abort()
  notice.value = '已停止等待，服务端状态可能已改变；请使用原图片的核对并重试。'
}
onMounted(() => {
  expiryTimer = setInterval(() => {
    clock.value = Date.now()
    captureDrafts.prune()
    if (
      (hasContent.value || savedUntil.value > 0) &&
      clock.value >= Math.max(openedAt.value, savedUntil.value - DRAFT_TTL_MS) + DRAFT_TTL_MS
    ) {
      if (key.value) captureDrafts.remove(key.value)
      clearForm()
      notice.value = '草稿保留时间已到，当前照片选择和文字已清除。'
    }
  }, 15000)
})
onBeforeUnmount(() => {
  generation++
  clearForm()
  detail.dispose()
  pager.dispose()
  unregister()
  if (expiryTimer) clearInterval(expiryTimer)
})
</script>

<template>
  <section class="ct-inspections">
    <header class="ct-inspections__header">
      <h1>
        <ClipboardList :size="26" aria-hidden="true" />{{
          isDetail ? '巡检任务与人工采集' : '我的巡检'
        }}
      </h1>
      <button v-if="isDetail" type="button" @click="openTask()">
        <ArrowLeft :size="16" aria-hidden="true" />返回任务列表
      </button>
    </header>
    <p v-if="notice" role="status" class="ct-notice">{{ notice }}</p>
    <p v-if="feedback" role="alert">
      {{ feedback.message
      }}<span v-if="feedback.requestId"> 请求编号：{{ feedback.requestId }}</span>
    </p>
    <CapabilityState
      v-if="!scope || !['ready', 'empty'].includes(loadState.status)"
      :state="loadState.status"
      :message="loadFeedback?.message"
      :request-id="loadFeedback?.requestId"
      :retryable="!!scope && ['failed', 'stale'].includes(loadState.status)"
      :pending="loadState.pending"
      @retry="read"
    />
    <template v-else-if="!isDetail">
      <div class="ct-filters">
        <label
          >负责人<select v-model="assigneeFilter">
            <option value="mine">分派给我</option>
            <option value="all">全部可见任务</option>
          </select></label
        ><label
          >任务状态<select v-model="stateFilter">
            <option value="all">全部</option>
            <option v-for="state in inspectionStates" :key="state" :value="state">
              {{ stateLabels[state] }}
            </option>
          </select></label
        >
      </div>
      <p class="ct-muted">
        筛选当前已加载的 {{ pager.state.data?.items.length ?? 0 }} 项任务。{{
          pager.state.data?.next_cursor ? '尚有更多任务，请继续加载。' : '已加载全部可见任务。'
        }}
      </p>
      <CapabilityState
        v-if="!visible.length"
        state="empty"
        title="没有符合当前筛选的任务"
        message="可切换负责人、状态或加载更多；任务由项目负责人分派。"
      />
      <ul class="ct-task-list">
        <li v-for="item in visible" :key="item.id">
          <button type="button" class="ct-task" @click="openTask(item.id)">
            <span>巡检任务 {{ item.id.slice(0, 8) }}</span
            ><StatusTag
              :label="stateLabels[item.state]"
              :tone="item.state === 'draft' ? 'pending' : 'neutral'"
            /><span
              >{{ item.assignee_account_id === scope.accountId ? '分派给我' : '其他负责人' }} ·
              {{ item.points.length }} 个观察点</span
            ><span>期限：{{ time(item.due_at) }}</span
            ><span
              v-if="
                Date.parse(item.due_at) < Date.parse(pager.state.data!.evaluated_at) &&
                item.state === 'draft'
              "
              class="ct-overdue"
              >截至本次刷新时已超期，接收图片前需负责人核对</span
            >
          </button>
        </li>
      </ul>
      <button
        v-if="pager.state.data?.next_cursor"
        type="button"
        :disabled="pager.state.pending"
        @click="read"
      >
        加载更多任务
      </button>
    </template>
    <template v-else-if="detail.state.data && execution">
      <section class="ct-task-summary">
        <h2>{{ detail.state.data.plan.name }}</h2>
        <StatusTag
          :label="stateLabels[execution.state]"
          :tone="execution.state === 'draft' ? 'pending' : 'neutral'"
        />
        <p>计划编码：{{ detail.state.data.plan.code }} · 期限：{{ time(execution.due_at) }}</p>
        <p>{{ detail.state.data.plan.scope_description }}</p>
        <p class="ct-muted">任务编号：{{ execution.id }} · 当前版本 {{ execution.version }}</p>
        <button type="button" @click="openWorkbench">前往人工巡检工作台</button>
        <label
          >选择观察点<select :value="selectedPointId" :disabled="busy" @change="switchPoint">
            <option
              v-for="item in detail.state.data.points"
              :key="item.asset_id"
              :value="item.asset_id"
            >
              {{ item.code }} · {{ item.name }}
            </option>
          </select></label
        >
      </section>
      <section v-if="point" class="ct-point">
        <h2><MapPin :size="20" aria-hidden="true" />{{ point.name }}</h2>
        <p>稳定编码：{{ point.code }} · 档案版本 {{ point.version }}</p>
        <dl>
          <dt>位置说明</dt>
          <dd>{{ point.location_description }}</dd>
          <dt>复拍要求</dt>
          <dd>{{ point.recapture_requirements }}</dd>
        </dl>
        <button
          type="button"
          @click="
            router.push({
              name: 'asset-version',
              params: {
                projectId: scope.projectId,
                assetId: point.asset_id,
                version: point.version,
              },
            })
          "
        >
          查看该版本档案
        </button>
      </section>
      <p v-if="!canCapture" class="ct-notice">
        此任务当前只读。分派给本人的待采集或待补充任务可填写观察和接收图片。
      </p>
      <form
        v-else
        class="ct-capture-form"
        :inert="workbench?.busy"
        novalidate
        @submit.prevent="saveDraft"
      >
        <h2>现场观察与图片</h2>
        <p>接收图片后，在下方人工巡检工作台保存观察、选择图片用途并提交复核。</p>
        <FormField
          id="capture-material"
          label="材质说明"
          required
          :error="fieldErrors.material"
          help="据实际观察填写；不能确认时填写“不确定”，不推断材料等级。"
          ><template #default="{ controlAttrs }"
            ><input
              v-bind="controlAttrs"
              v-model="form.material"
              maxlength="200"
              :disabled="busy" /></template
        ></FormField>
        <FormField
          id="capture-observation"
          label="观察说明"
          required
          :error="fieldErrors.observation"
          ><template #default="{ controlAttrs }">
            <textarea
              v-bind="controlAttrs"
              v-model="form.observation"
              rows="4"
              maxlength="2000"
              :disabled="busy"
            /></template
        ></FormField>
        <LocalDictation
          v-if="
            extensions.dictation &&
            canCapture &&
            !busy &&
            workspace.state.account &&
            !workspace.state.revalidating
          "
          :key="key"
          :actor="workspace.state.account.display_name"
          @confirmed="form.observation = $event"
        />
        <VideoEvidenceExtension
          v-if="extensions.video && scope && execution && point && !workspace.state.revalidating"
          :key="`video-${key}`"
          :project-id="scope.projectId"
          :point-id="point.asset_id"
          :point-version="point.version"
          :execution-id="execution.id"
          :csrf="workspace.state.csrf"
          :available="canCapture"
          :disabled="busy"
        />
        <FormField
          id="capture-limitations"
          label="观察或采集限制"
          required
          :error="fieldErrors.limitations"
          help="记录遮挡、无法接近等限制；无已知限制时也请明确说明。"
          ><template #default="{ controlAttrs }">
            <textarea
              v-bind="controlAttrs"
              v-model="form.limitations"
              rows="3"
              maxlength="2000"
              :disabled="busy || metadataLocked"
            /></template
        ></FormField>
        <details
          class="ct-metadata"
          :open="
            captureFields.some((field) => !!fieldErrors[field.key]) || !!fieldErrors.capturedAt
          "
        >
          <summary>采集时间与依据（上传前必填依据）</summary>
          <p>填写已有记录编号，不将填写这些编号等同许可已通过。</p>
          <FormField
            v-for="field in captureFields"
            :id="`capture-${field.key}`"
            :key="field.key"
            :label="field.label"
            required
            :error="fieldErrors[field.key]"
            ><template #default="{ controlAttrs }"
              ><input
                v-bind="controlAttrs"
                v-model="form[field.key]"
                maxlength="256"
                :disabled="busy || metadataLocked" /></template></FormField
          ><FormField
            id="capture-time"
            label="拍摄时间"
            :error="fieldErrors.capturedAt"
            help="留空表示未知；填写时间按当前设备时区记录，来源标为人工填写。"
            ><template #default="{ controlAttrs }"
              ><input
                v-bind="controlAttrs"
                v-model="form.capturedAt"
                type="datetime-local"
                :disabled="busy || metadataLocked" /></template></FormField
          ><label
            >时间确定性<select v-model="form.timeCertainty" :disabled="busy || metadataLocked">
              <option value="estimated">估计时间</option>
              <option value="known">已核对时间</option>
            </select></label
          >
          <p v-if="metadataLocked">已开始上传的采集信息固定保留，重试不会替换原请求内容。</p>
        </details>
        <fieldset :disabled="busy || metadataLocked" class="ct-quality">
          <legend>图片质量人工检查</legend>
          <p>以下是人工填写的采集提示，不是自动诊断；标尺存在也不代表已完成尺度标定。</p>
          <label
            >清晰度<select v-model="form.sharpness">
              <option value="unknown">尚未检查</option>
              <option value="clear">画面清晰</option>
              <option value="blurred">画面模糊</option>
            </select></label
          >
          <label
            >曝光<select v-model="form.exposure">
              <option value="unknown">尚未检查</option>
              <option value="usable">曝光可用</option>
              <option value="overexposed">过曝</option>
              <option value="underexposed">欠曝</option>
            </select></label
          >
          <label
            >标尺<select v-model="form.scale">
              <option value="unknown">尚未检查</option>
              <option value="absent">没有标尺</option>
              <option value="present">画面中有标尺</option>
            </select></label
          >
          <FormField id="capture-quality-note" label="质量备注"
            ><template #default="{ controlAttrs }">
              <textarea
                v-bind="controlAttrs"
                v-model="form.qualityNote"
                maxlength="500"
                rows="2"
              /></template
          ></FormField>
        </fieldset>
        <CapturePanel
          :items="captureItems"
          :available="canCapture"
          :pending="busy"
          @select="selectPhotos"
          @retry="upload"
        />
        <label class="ct-camera"
          ><Camera :size="18" aria-hidden="true" />使用设备相机<input
            type="file"
            accept="image/jpeg,image/png,image/webp"
            capture="environment"
            :disabled="busy"
            @change="camera"
        /></label>
        <p class="ct-muted">
          相机入口由设备支持情况决定。每次最多 5 张，每张不超过 20 MiB，总量不超过 40
          MiB；图片仅在当前标签页保留。
        </p>
        <ul class="ct-photo-list">
          <li v-for="photo in photos" :key="photo.id">
            <img :src="previews[photo.id]" :alt="`待接收图片：${photo.file.name}`" /><strong>{{
              photo.file.name
            }}</strong
            ><span>{{ Math.ceil(photo.file.size / 1024) }} KiB</span>
            <div class="ct-photo-actions">
              <button
                v-if="photo.attempt && canCorrectUpload(photo.attempt)"
                type="button"
                :disabled="busy"
                @click="correctPhoto(photo)"
              >
                修正采集信息
              </button>
              <button
                v-if="!photo.attempt"
                type="button"
                :disabled="busy"
                @click="upload(photo.id)"
              >
                接收这张图片</button
              ><button
                v-else-if="!photo.attempt.result"
                type="button"
                :disabled="busy"
                @click="upload(photo.id)"
              >
                核对并重试</button
              ><button type="button" :disabled="busy" @click="removePhoto(photo)">
                移除本页选择
              </button>
            </div>
            <section v-if="photo.ingestion" class="ct-image-result" aria-label="图片接入结果">
              <p>
                原件：{{ photo.ingestion.original?.width }} ×
                {{ photo.ingestion.original?.height }} 像素；规范化：{{
                  photo.ingestion.normalized?.width
                }}
                × {{ photo.ingestion.normalized?.height }} 像素。
              </p>
              <p>
                拍摄时间：{{
                  photo.ingestion.capture_time.captured_at
                    ? time(photo.ingestion.capture_time.captured_at)
                    : '未知'
                }}（{{
                  { unknown: '来源未知', manual: '人工填写', exif: '图片元数据' }[
                    photo.ingestion.capture_time.capture_time_source
                  ]
                }}）
              </p>
              <ul>
                <li v-for="hint in photo.ingestion.hints" :key="hint">
                  {{ ingestionHintLabels[hint] }}
                </li>
              </ul>
              <p>未作病害诊断；仅支持像素或相对描述，不能据此换算毫米。</p>
            </section>
            <button
              v-else-if="photo.attempt?.result"
              type="button"
              :disabled="busy"
              @click="retryIngestion(photo)"
            >
              读取图片接入提示（不会重新上传）
            </button>
          </li>
        </ul>
        <button v-if="busy" type="button" @click="stopUpload">停止等待并保留输入</button>
        <div class="ct-draft-actions">
          <button type="submit" class="ct-primary-button" :disabled="busy">暂存本次草稿</button
          ><button type="button" :disabled="busy" @click="discard">清除本次草稿</button>
        </div>
        <p class="ct-draft-note">
          仅当前标签页，刷新或关闭后丢失，30
          分钟到期。退出登录、切换项目或授权变化也会清除。未实现离线自动同步；暂存不会将观察文字保存到服务器。{{
            savedUntil ? `本次暂存到期：${time(new Date(savedUntil).toISOString())}` : ''
          }}
        </p>
      </form>
      <ManualInspectionWorkbench
        v-if="point && scope"
        v-show="!workspace.state.revalidating"
        :key="[scopeKey, execution.id, execution.version].join(':')"
        ref="workbench"
        :inspection="execution"
        :points="detail.state.data.points"
        :point="point"
        :photos="photos"
        :capture-form="form"
        :csrf="workspace.state.csrf"
        :uploading="busy"
        :writable="canCapture"
        :assigned="
          execution.assignee_account_id === scope.accountId &&
          execution.assignee_actor_id === scope.actorId
        "
        :pending-elsewhere="pendingSelection"
        @submitted="afterSubmission"
        @restricted="restricted"
        @refresh-task="guard() && read()"
      />
    </template>
  </section>
</template>
<style scoped>
.ct-inspections {
  max-width: 1080px;
  margin: 0 auto;
  min-width: 0;
}
.ct-inspections__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
h1,
h2 {
  display: flex;
  align-items: center;
  gap: 10px;
}
h1 {
  font-size: 26px;
}
h2 {
  font-size: 20px;
}
button {
  min-height: 44px;
}
select {
  display: block;
  width: 100%;
  font: inherit;
  padding: 10px;
  border: 1px solid var(--ct-border);
  border-radius: 8px;
  background: var(--ct-surface);
  color: var(--ct-text);
}
.ct-filters {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
}
.ct-filters label {
  flex: 1;
  min-width: 150px;
}
.ct-muted,
.ct-draft-note {
  color: var(--ct-muted);
  font-size: 14px;
  line-height: 1.7;
}
.ct-notice {
  padding: 14px 16px;
  background: var(--ct-surface);
  border-left: 4px solid var(--ct-brand);
  overflow-wrap: anywhere;
}
.ct-task-list,
.ct-photo-list {
  list-style: none;
  padding: 0;
  display: grid;
  gap: 16px;
}
.ct-task-list {
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr));
}
.ct-task {
  width: 100%;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 20px;
  background: var(--ct-surface);
  border: 1px solid var(--ct-border);
  border-radius: 12px;
}
.ct-task-summary,
.ct-point,
.ct-capture-form {
  padding: 24px;
  background: var(--ct-surface);
  border: 1px solid var(--ct-border);
  border-radius: 12px;
  margin: 20px 0;
  overflow-wrap: anywhere;
}
.ct-point dd {
  margin: 4px 0 16px;
  white-space: pre-wrap;
}
.ct-point dt {
  font-weight: 600;
}
.ct-overdue {
  color: var(--ct-error);
}
.ct-metadata {
  border: 1px solid var(--ct-border);
  padding: 16px;
  margin: 16px 0;
  border-radius: 8px;
}
.ct-quality {
  border: 1px solid var(--ct-border);
  border-radius: 8px;
  padding: 16px;
  margin: 16px 0;
  min-width: 0;
}
.ct-quality label {
  display: block;
  margin-bottom: 14px;
}
.ct-image-result {
  font-size: 14px;
  line-height: 1.7;
}
.ct-image-result ul {
  padding-left: 20px;
}
.ct-metadata summary {
  cursor: pointer;
  min-height: 32px;
  font-weight: 600;
}
.ct-camera {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-top: 20px;
}
.ct-camera input {
  max-width: 100%;
  width: 100%;
  min-height: 44px;
}
.ct-photo-list {
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr));
}
.ct-photo-list li {
  display: flex;
  flex-direction: column;
  gap: 10px;
  border: 1px solid var(--ct-border);
  border-radius: 8px;
  padding: 14px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.ct-photo-list img {
  width: 100%;
  height: 180px;
  object-fit: contain;
  background: var(--ct-background);
}
.ct-photo-actions,
.ct-draft-actions {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}
.ct-draft-actions {
  margin-top: 24px;
}
.ct-draft-note {
  margin-bottom: 0;
}
@media (max-width: 600px) {
  h1 {
    font-size: 22px;
  }
  .ct-task-summary,
  .ct-point,
  .ct-capture-form {
    padding: 16px;
  }
  .ct-draft-actions button {
    width: 100%;
  }
  .ct-inspections__header > button {
    width: 100%;
  }
  .ct-filters {
    gap: 12px;
  }
}
</style>
