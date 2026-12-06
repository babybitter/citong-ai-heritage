<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { inspectionApi, type Inspection } from '../../services/inspections.ts'
import { workbenchApi, type Observation } from '../../services/workbench.ts'
import { createCommandRetry } from '../../domain/inspection-workbench.ts'
import { followupApi, type Followup, type FeedbackBody } from '../../services/followups.ts'
import { ApiFailure, failureFeedback } from '../../services/transport.ts'
const props = defineProps<{ task: Followup; csrf: string }>()
const emit = defineEmits<{ updated: []; restricted: [unknown] }>()
const executions = ref<Inspection[]>([]),
  observations = ref<Observation[]>([]),
  execId = ref(''),
  obsId = ref('')
const selected = computed(() => observations.value.find((o) => o.observation_id === obsId.value))
const views = ref<Record<string, string>>({}),
  description = ref(''),
  limitations = ref(''),
  notice = ref(''),
  problem = shallowRef<unknown>(null)
const cursor = ref<string | null>(null),
  listed = ref(false),
  loading = ref(false),
  sending = ref(false),
  uncertain = ref(false)
const controller = new AbortController()
const retry = createCommandRetry()
const dirty = computed(
  () =>
    !!(
      description.value.trim() ||
      limitations.value.trim() ||
      Object.values(views.value).some(Boolean) ||
      uncertain.value
    ),
)
defineExpose({ dirty, busy: computed(() => sending.value) })
onBeforeUnmount(() => controller.abort())
function fail(e: unknown) {
  if (!controller.signal.aborted) {
    problem.value = e
    emit('restricted', e)
  }
}
async function loadExecutions() {
  if (loading.value || sending.value) return
  loading.value = true
  problem.value = null
  try {
    const p = await inspectionApi.list(props.task.project_id, cursor.value, controller.signal)
    if (controller.signal.aborted) return
    executions.value.push(
      ...p.items.filter(
        (x) =>
          x.assignee_account_id === props.task.assignee_account_id &&
          x.points.some(
            (q) =>
              q.asset_id === props.task.point_id && q.asset_version === props.task.point_version,
          ),
      ),
    )
    cursor.value = p.next_cursor
    listed.value = true
  } catch (e) {
    fail(e)
  } finally {
    loading.value = false
  }
}
let query: AbortController | undefined
watch(execId, async (id) => {
  query?.abort()
  observations.value = []
  obsId.value = ''
  problem.value = null
  if (!id) return
  const own = new AbortController()
  query = own
  try {
    const rows = await workbenchApi.list(
      props.task.project_id,
      id,
      AbortSignal.any([controller.signal, own.signal]),
    )
    if (own.signal.aborted || controller.signal.aborted) return
    observations.value = rows.filter(
      (o) =>
        o.point_id === props.task.point_id &&
        o.point_version === props.task.point_version &&
        o.author_account_id === props.task.assignee_account_id &&
        ['submitted', 'awaiting_review'].includes(o.execution_state) &&
        o.evidence_state === 'bound' &&
        o.snapshot_id &&
        o.manifest_sha256 &&
        o.observation_id !== props.task.baseline?.observation_id,
    )
  } catch (e) {
    if (!own.signal.aborted) fail(e)
  }
})
watch(obsId, () => {
  views.value = {}
})
async function submit() {
  if (sending.value || !props.csrf) return
  let body: FeedbackBody | { expected_version: string; reason: string }
  const starting = props.task.state === 'unclaimed'
  if (starting) {
    body = { expected_version: props.task.version, reason: '受派人开始复查' }
  } else {
    const o = selected.value
    if (
      !o?.snapshot_id ||
      !o.manifest_sha256 ||
      !description.value.trim() ||
      !limitations.value.trim()
    ) {
      notice.value = '请选择已提交的独立观察，并填写反馈及视角限制。'
      return
    }
    const chosen = Object.entries(views.value)
      .filter(([, id]) => id)
      .map(([view, file_id]) => ({ view, file_id }))
    if (new Set(chosen.map((v) => v.file_id)).size !== chosen.length) {
      notice.value = '每个规定视角须选择独立图片。'
      return
    }
    body = {
      expected_version: props.task.version,
      reason: '提交复查观察与视角证据',
      source: {
        execution_id: o.execution_id,
        observation_id: o.observation_id,
        observation_version: o.version,
        snapshot_id: o.snapshot_id,
        manifest_sha256: o.manifest_sha256,
      },
      views: chosen,
      observation: description.value.trim(),
      limitations: limitations.value.trim(),
    }
  }
  const kind = starting ? 'start' : 'feedback'
  sending.value = true
  problem.value = null
  try {
    await followupApi.act(
      props.task,
      kind,
      body,
      props.csrf,
      retry.key(kind, props.task.followup_id, body),
      controller.signal,
    )
    if (!controller.signal.aborted) {
      uncertain.value = false
      retry.clear()
      emit('updated')
    }
  } catch (e) {
    if (e instanceof ApiFailure && [401, 403, 404, 409, 422].includes(e.status)) {
      retry.clear()
      uncertain.value = false
    } else uncertain.value = true
    fail(e)
  } finally {
    sending.value = false
  }
}
</script>
<template>
  <section>
    <h2>执行复查</h2>
    <button v-if="task.state === 'unclaimed'" type="button" :disabled="sending" @click="submit">
      开始本次复查
    </button>
    <template v-else>
      <fieldset :disabled="sending || uncertain">
        <legend>选择本次新观察</legend>
        <p>在同一点位的巡检任务保存观察并提交，再回到这里绑定证据。</p>
        <button v-if="!listed || cursor" type="button" :disabled="loading" @click="loadExecutions">
          {{ listed ? '继续载入巡检任务' : '读取我的巡检任务' }}
        </button>
        <p v-if="listed && !executions.length">当前已加载任务中没有匹配点位。</p>
        <label
          >巡检任务<select v-model="execId">
            <option value="">请选择</option>
            <option v-for="e in executions" :key="e.id" :value="e.id">
              {{ e.id }} · {{ new Date(e.due_at).toLocaleString('zh-CN') }}
            </option>
          </select></label
        >
        <RouterLink
          v-if="execId"
          :to="{
            name: 'inspection-detail',
            params: { projectId: task.project_id, inspectionId: execId },
          }"
          >打开巡检任务采集新观察</RouterLink
        >
        <label
          >已绑定证据的新观察<select v-model="obsId">
            <option value="">请选择</option>
            <option v-for="o in observations" :key="o.observation_id" :value="o.observation_id">
              {{ o.code }} · v{{ o.version }} · {{ o.description }}
            </option>
          </select></label
        >
        <label v-for="r in task.requirements" :key="r.view"
          >{{ r.view
          }}<select v-model="views[r.view]">
            <option value="">待补充</option>
            <option
              v-for="f in selected?.files.filter((f) => f.role === r.role)"
              :key="f.file_id"
              :value="f.file_id"
            >
              {{ f.file_id }}
            </option>
          </select></label
        >
        <label>复查观察<textarea v-model="description" maxlength="2000" /></label>
        <label
          >视角、光照、标尺或无法按原角度复拍的原因<textarea
            v-model="limitations"
            maxlength="2000"
          />
        </label>
      </fieldset>
      <button type="button" :disabled="sending" @click="submit">
        {{ uncertain ? '用原请求核对并重试' : '提交复查反馈' }}
      </button>
    </template>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="problem" role="alert">{{ failureFeedback(problem).message }}</p>
  </section>
</template>
<style scoped>
fieldset {
  display: grid;
  gap: 12px;
  min-width: 0;
  margin: 10px 0;
  padding: 14px;
  border: 1px solid var(--ct-border);
}
label {
  display: grid;
  gap: 5px;
}
select,
textarea {
  max-width: 100%;
  min-width: 0;
}
textarea {
  min-height: 70px;
}
</style>
