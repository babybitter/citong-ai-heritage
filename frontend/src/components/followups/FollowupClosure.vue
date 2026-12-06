<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { followupApi, type Followup } from '../../services/followups.ts'
import { reviewWorkbenchApi, type Review } from '../../services/review-workbench.ts'
import { ApiFailure, failureFeedback } from '../../services/transport.ts'
import { UUID } from '../../services/api.ts'
import { createCommandRetry } from '../../domain/inspection-workbench.ts'

const props = defineProps<{ task: Followup; account: string; csrf: string | null }>()
const emit = defineEmits<{ updated: []; restricted: [e: unknown] }>()
const names = {
  route: '交独立专家验收',
  accept: '采用签认并验收',
  return: '退回补拍',
  close: '复核关闭',
}
type Action = keyof typeof names
const manager = computed(() => props.account === props.task.manager_account_id)
const expert = computed(() => props.account === props.task.expert_account_id)
const actions = computed<Action[]>(() => {
  if (manager.value && props.task.state === 'feedback_submitted') return ['route']
  if (manager.value && props.task.state === 'awaiting_acceptance') return ['return']
  if (expert.value && props.task.state === 'awaiting_acceptance') return ['accept']
  if (manager.value && props.task.state === 'professionally_checked') return ['return', 'close']
  return []
})
const mode = ref<Action | null>(null),
  reason = ref(''),
  expertId = ref(''),
  selected = ref('')
const problem = ref(''),
  loading = ref(false),
  sending = ref(false),
  uncertain = ref(false),
  cursor = ref<string | null>(null)
const decisions = shallowRef<Review[]>([])
const selectedReview = computed(() => decisions.value.find((r) => r.review_id === selected.value))
const ctl = new AbortController(),
  retry = createCommandRetry()
const dirty = computed(
  () =>
    !!(
      mode.value &&
      (reason.value.trim() || expertId.value.trim() || selected.value || uncertain.value)
    ),
)
defineExpose({ dirty, busy: computed(() => sending.value) })
onBeforeUnmount(() => ctl.abort())
function fail(e: unknown) {
  if (ctl.signal.aborted) return
  problem.value = failureFeedback(e).message
  emit('restricted', e)
}
async function loadReviews() {
  if (loading.value || !props.task.feedback) return
  loading.value = true
  try {
    const source = props.task.feedback.source
    const page = await reviewWorkbenchApi.list(props.task.project_id, cursor.value, ctl.signal)
    const choices = page.items.filter(
      (r) =>
        r.execution_id === source.execution_id &&
        r.expert_account_id === props.account &&
        r.professional_scope === props.task.professional_scope &&
        r.decision_id &&
        ['confirmed', 'corrected'].includes(r.state),
    )
    const matched = await Promise.all(
      choices.map((r) =>
        reviewWorkbenchApi.detail(props.task.project_id, r.review_id, r.version, ctl.signal),
      ),
    )
    if (ctl.signal.aborted) return
    decisions.value = [
      ...decisions.value,
      ...matched.filter((r) =>
        r.sources.some(
          (s) =>
            s.observation_id === source.observation_id &&
            s.observation_version === source.observation_version &&
            s.snapshot_id === source.snapshot_id &&
            s.manifest_sha256 === source.manifest_sha256,
        ),
      ),
    ]
    cursor.value = page.next_cursor
    if (!selected.value && decisions.value.length === 1)
      selected.value = decisions.value[0]!.review_id
  } catch (e) {
    fail(e)
  } finally {
    loading.value = false
  }
}
function reset() {
  mode.value = null
  reason.value = expertId.value = selected.value = problem.value = ''
  retry.clear()
  uncertain.value = false
  decisions.value = []
  cursor.value = null
}
function begin(action: Action) {
  reset()
  mode.value = action
  if (action === 'accept') void loadReviews()
}
async function commit() {
  const action = mode.value,
    t = props.task
  if (
    !action ||
    !actions.value.includes(action) ||
    !props.csrf ||
    sending.value ||
    !reason.value.trim()
  )
    return
  if (action === 'route' && !UUID.test(expertId.value.trim())) {
    problem.value = '请填写项目内接收专家的账号编号。'
    return
  }
  const r = selectedReview.value
  if (action === 'accept' && !r?.decision_id) {
    problem.value = '需要针对本次证据版本的独立签认。'
    return
  }
  const body = {
    expected_version: t.version,
    reason: reason.value.trim(),
    ...(action === 'route' ? { expert_account_id: expertId.value.trim() } : {}),
    ...(action === 'accept' && r && r.decision_id
      ? { review_id: r.review_id, review_version: r.version, decision_id: r.decision_id }
      : {}),
  }
  sending.value = true
  problem.value = ''
  try {
    await followupApi.act(
      t,
      action,
      body,
      props.csrf,
      retry.key(action, t.followup_id, body),
      ctl.signal,
    )
    if (!ctl.signal.aborted) {
      reset()
      emit('updated')
    }
  } catch (e) {
    if (e instanceof ApiFailure && [400, 401, 403, 404, 409, 422].includes(e.status)) {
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
  <section
    v-if="actions.length || task.acceptance || task.state === 'closed'"
    aria-label="复查验收与关闭"
  >
    <h2>复查验收与关闭</h2>
    <p v-if="task.acceptance">
      验收依据 ·
      <RouterLink
        :to="{
          name: 'review-version',
          params: {
            projectId: task.project_id,
            reviewId: task.acceptance.review_id,
            version: task.acceptance.review_version,
          },
        }"
        >复核版本 v{{ task.acceptance.review_version }}</RouterLink
      >
      · 决定 {{ task.acceptance.decision_id }}
    </p>
    <p v-if="task.state === 'closed'">关闭理由 · {{ task.reason }}</p>
    <div v-if="!mode">
      <button v-for="op in actions" :key="op" type="button" @click="begin(op)">
        {{ names[op] }}
      </button>
    </div>
    <form v-if="mode" @submit.prevent="commit">
      <h3>{{ names[mode] }}</h3>
      <p>复查任务 {{ task.followup_id }} · 版本 {{ task.version }}</p>
      <p v-if="mode === 'close'">
        确认本次复查证据和已签认决定后，将关闭此项复查。原观察、病害事项及历史意见继续保留。
      </p>
      <p v-if="task.feedback">
        反馈观察 {{ task.feedback.source.observation_id }} / v{{
          task.feedback.source.observation_version
        }}
        · 快照 {{ task.feedback.source.snapshot_id }} · 已绑定
        {{ task.feedback.views.length }} 个视角
      </p>
      <fieldset :disabled="sending || uncertain">
        <label v-if="mode === 'route'"
          >接收专家账号编号<input v-model.trim="expertId" maxlength="36" required
        /></label>
        <template v-if="mode === 'accept'">
          <label
            >与本次反馈匹配的签认<select v-model="selected" required>
              <option value="">请选择</option>
              <option v-for="r in decisions" :value="r.review_id" :key="r.review_id">
                {{ r.review_id }} · v{{ r.version }}
              </option>
            </select></label
          >
          <p v-if="!decisions.length && !loading">已读取范围内没有本人对该证据版本的已签认意见。</p>
          <button v-if="cursor" type="button" :disabled="loading" @click="loadReviews">
            继续读取签认
          </button>
          <RouterLink :to="{ name: 'project-reviews', params: { projectId: task.project_id } }"
            >查看专家复核工作台</RouterLink
          >
        </template>
        <label
          >{{ mode === 'close' ? '关闭理由' : '操作理由'
          }}<textarea v-model.trim="reason" maxlength="2000" required />
        </label>
      </fieldset>
      <button
        type="submit"
        :disabled="
          sending ||
          loading ||
          (!uncertain && mode === 'accept' && (!selectedReview || task.missing_views.length > 0))
        "
      >
        {{ uncertain ? '用原请求核对结果' : mode === 'close' ? '确认关闭复查' : '确认提交' }}
      </button>
      <button v-if="!uncertain" type="button" :disabled="sending || loading" @click="reset">
        取消
      </button>
      <button v-else type="button" :disabled="sending" @click="emit('updated')">
        读取当前任务
      </button>
    </form>
    <p v-if="problem" role="alert">{{ problem }}</p>
  </section>
</template>
<style scoped>
section,
fieldset,
label {
  display: grid;
  gap: 0.5rem;
}
section {
  overflow-wrap: anywhere;
}
fieldset {
  max-width: 42rem;
}
button {
  width: fit-content;
}
textarea {
  min-height: 5rem;
}
</style>
