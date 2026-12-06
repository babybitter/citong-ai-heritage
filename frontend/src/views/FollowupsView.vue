<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { workspace } from '../state/workspace.ts'
import { followupApi, type Followup, type Comparison } from '../services/followups.ts'
import { assetApi, type Asset } from '../services/assets.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
import { createCursorPager } from '../domain/async-resource.ts'
import { registerNavigationGuard } from '../domain/navigation-guard.ts'
import FollowupEvidence from '../components/followups/FollowupEvidence.vue'
import FollowupFeedback from '../components/followups/FollowupFeedback.vue'
import FollowupClosure from '../components/followups/FollowupClosure.vue'

const route = useRoute()
const project = computed(() => workspace.state.capabilities?.project.id ?? '')
const visible = computed(
  () =>
    workspace.state.context === 'ready' &&
    workspace.state.sessionState === 'authenticated' &&
    workspace.state.capabilities?.navigation_keys.includes('followups') &&
    project.value === route.params.projectId,
)
const scope = computed(() =>
  visible.value
    ? [
        project.value,
        workspace.state.account?.id,
        workspace.state.account?.actor_subject_id,
        workspace.state.capabilities?.authorization_version,
      ].join(':')
    : '',
)
const target = computed(() =>
  typeof route.params.followupId === 'string' ? route.params.followupId : undefined,
)
const revision = computed(() =>
  typeof route.params.version === 'string' ? route.params.version : undefined,
)
const condition = computed(() =>
  typeof route.params.conditionId === 'string' ? route.params.conditionId : undefined,
)
const overdue = ref(false),
  task = shallowRef<Followup | null>(null),
  point = shallowRef<Asset | null>(null),
  baseline = shallowRef<Comparison | null>(null),
  feedback = shallowRef<Comparison | null>(null)
const failure = shallowRef<unknown>(null),
  pending = ref(false),
  comparisonPending = ref(false)
const editor = ref<InstanceType<typeof FollowupFeedback> | null>(null)
const closure = ref<InstanceType<typeof FollowupClosure> | null>(null)
const canAct = computed(
  () =>
    !revision.value &&
    workspace.state.account?.id === task.value?.assignee_account_id &&
    workspace.state.account?.actor_subject_id === task.value?.assignee_actor_id &&
    ['unclaimed', 'in_progress'].includes(task.value?.state ?? ''),
)
const states: Record<Followup['state'], string> = {
  unclaimed: '待执行',
  in_progress: '执行中',
  feedback_submitted: '已提交反馈',
  awaiting_acceptance: '待独立验收',
  professionally_checked: '已专业验收',
  closed: '复查任务已关闭',
  cancelled: '已取消',
}
const labels = { overall: '全景', context: '环境', detail: '细部' }
const pager = createCursorPager(
  (_scope, cursor, signal) =>
    followupApi.list(project.value, condition.value, overdue.value, cursor, signal),
  (t) => t.followup_id,
)
let request: AbortController | undefined, comparisonRequest: AbortController | undefined
const time = (v: string) => new Date(v).toLocaleString('zh-CN')
function clean() {
  request?.abort()
  comparisonRequest?.abort()
  task.value = null
  point.value = null
  baseline.value = null
  feedback.value = null
  failure.value = null
  pending.value = false
  comparisonPending.value = false
}
function restricted(error: unknown) {
  if (error instanceof ApiFailure && [401, 403, 404].includes(error.status)) {
    clean()
    pager.reset('')
    failure.value = error
    if (error.status === 401) workspace.invalidateSession()
  }
}
async function read() {
  clean()
  if (!scope.value || !target.value) return
  const active = new AbortController()
  request = active
  pending.value = true
  try {
    const value = await followupApi.detail(
      project.value,
      target.value,
      revision.value,
      active.signal,
    )
    const asset = await assetApi.detail(
      project.value,
      value.point_id,
      value.point_version,
      active.signal,
    )
    if (active.signal.aborted) return
    if (asset.kind !== 'point') throw new ApiFailure(0, 'invalid-response')
    task.value = value
    point.value = asset
  } catch (e) {
    if (!active.signal.aborted) {
      restricted(e)
      failure.value = e
    }
  } finally {
    if (!active.signal.aborted) pending.value = false
  }
}
async function more() {
  const own = scope.value
  await pager.next()
  if (own === scope.value) restricted(pager.state.error)
}
async function comparison() {
  const t = task.value
  if (!t || comparisonPending.value) return
  const active = new AbortController()
  comparisonRequest = active
  comparisonPending.value = true
  failure.value = null
  try {
    const [a, b] = await Promise.all([
      t.baseline ? followupApi.comparison(t, 'baseline', active.signal) : null,
      t.feedback ? followupApi.comparison(t, 'feedback', active.signal) : null,
    ])
    if (!active.signal.aborted) {
      baseline.value = a
      feedback.value = b
    }
  } catch (e) {
    if (!active.signal.aborted) {
      restricted(e)
      failure.value = e
    }
  } finally {
    if (!active.signal.aborted) comparisonPending.value = false
  }
}
watch(
  () => [scope.value, target.value, revision.value, condition.value, overdue.value],
  () => {
    clean()
    pager.reset(scope.value)
    if (scope.value) {
      if (target.value) void read()
      else void more()
    }
  },
  { immediate: true, flush: 'sync' },
)
watch(
  () => workspace.state.revalidating,
  (waiting) => {
    if (waiting) {
      comparisonRequest?.abort()
      comparisonPending.value = false
      baseline.value = null
      feedback.value = null
    }
  },
)
const unregister = registerNavigationGuard(
  () =>
    !editor.value?.busy &&
    !closure.value?.busy &&
    (!(editor.value?.dirty || closure.value?.dirty) ||
      window.confirm('复查内容尚未保存，确定离开吗？')),
  () =>
    !!(editor.value?.dirty || editor.value?.busy || closure.value?.dirty || closure.value?.busy),
)
onBeforeUnmount(() => {
  unregister()
  clean()
  pager.dispose()
})
</script>
<template>
  <section class="followups">
    <h1>{{ target ? '复查任务与复拍对照' : condition ? '事项复查记录' : '复查任务' }}</h1>
    <p v-if="!scope" role="status">当前项目的复查任务不可用。</p>
    <template v-else>
      <p v-if="failure || pager.state.error" role="alert">
        {{ failureFeedback(failure ?? pager.state.error).message }}
      </p>
      <template v-if="!target">
        <RouterLink
          v-if="condition"
          :to="{ name: 'condition-detail', params: { projectId: project, conditionId: condition } }"
          >返回原病害时间线</RouterLink
        >
        <label><input v-model="overdue" type="checkbox" />仅看已逾期</label>
        <p v-if="pager.state.pending" role="status">正在读取复查任务…</p>
        <ul v-if="pager.state.data?.items.length" class="tasks">
          <li v-for="row in pager.state.data.items" :key="row.followup_id">
            <RouterLink
              :to="{
                name: 'followup-detail',
                params: { projectId: project, followupId: row.followup_id },
              }"
              >{{ row.instructions }}</RouterLink
            >
            · {{ states[row.state] }} · 截止 {{ time(row.due_at) }}
            <strong v-if="row.overdue">已逾期</strong>
          </li>
        </ul>
        <p v-else-if="pager.state.status === 'empty'">当前范围没有匹配的复查任务。</p>
        <button
          v-if="pager.state.data?.next_cursor || pager.state.error"
          :disabled="pager.state.pending"
          @click="more"
        >
          继续读取任务
        </button>
      </template>
      <template v-else>
        <RouterLink :to="{ name: 'project-followups', params: { projectId: project } }"
          >返回复查任务列表</RouterLink
        >
        <p v-if="pending" role="status">正在读取点位和复拍要求…</p>
        <button v-if="failure && !task" @click="read">重新读取任务</button>
        <template v-if="task && point">
          <header>
            <h2>{{ task.purpose === 'recapture' ? '复拍' : '复测' }} · {{ point.name }}</h2>
            <p>
              {{ states[task.state] }} · 任务版本 {{ task.version }} · 截止 {{ time(task.due_at) }}
              <strong v-if="task.overdue">已逾期</strong>
            </p>
          </header>
          <p>{{ task.instructions }}</p>
          <p>点位 {{ point.code }} · {{ point.location_description }}</p>
          <p>原点位要求：{{ point.recapture_requirements }}</p>
          <ul>
            <li v-for="r in task.requirements" :key="r.view">
              {{ r.view }} · {{ labels[r.role] }}
              <span v-if="task.missing_views.includes(r.view)">（待补充）</span>
            </li>
          </ul>
          <nav>
            <RouterLink
              :to="{
                name: 'asset-version',
                params: { projectId: project, assetId: task.point_id, version: task.point_version },
              }"
              >原观察点 v{{ task.point_version }}</RouterLink
            >
            <RouterLink
              :to="{
                name: 'condition-detail',
                params: { projectId: project, conditionId: task.condition_id },
              }"
              >返回原病害时间线</RouterLink
            >
            <RouterLink
              v-if="BigInt(task.version) > 1n"
              :to="{
                name: 'followup-version',
                params: {
                  projectId: project,
                  followupId: task.followup_id,
                  version: String(BigInt(task.version) - 1n),
                },
              }"
              >上一任务版本</RouterLink
            >
            <RouterLink
              v-if="revision"
              :to="{
                name: 'followup-detail',
                params: { projectId: project, followupId: task.followup_id },
              }"
              >当前任务版本</RouterLink
            >
          </nav>
          <section v-if="task.baseline || task.feedback">
            <h2>跨时间证据对照</h2>
            <p v-if="task.feedback">
              本次反馈：{{ task.feedback.observation }}。视角与限制：{{ task.feedback.limitations }}
            </p>
            <p>
              按各自的原始视角查看。角度、光照和距离会改变图像外观，两次图像未经配准和尺度标定。
            </p>
            <p v-if="!task.baseline">任务没有绑定原观察影像。</p>
            <button
              type="button"
              :disabled="comparisonPending || workspace.state.revalidating"
              @click="comparison"
            >
              读取本版证据
            </button>
            <div class="comparison" v-if="!workspace.state.revalidating">
              <FollowupEvidence
                v-if="baseline"
                label="原观察"
                :value="baseline"
                :csrf="workspace.state.csrf"
                :scope="scope"
                @restricted="restricted"
              />
              <FollowupEvidence
                v-if="feedback"
                label="本次复查"
                :value="feedback"
                :csrf="workspace.state.csrf"
                :scope="scope"
                @restricted="restricted"
              />
            </div>
          </section>
          <FollowupFeedback
            v-if="canAct"
            v-show="!workspace.state.revalidating"
            ref="editor"
            :key="task.followup_id + task.version"
            :task="task"
            :csrf="workspace.state.csrf"
            @updated="read"
            @restricted="restricted"
          />
          <FollowupClosure
            v-if="!revision && workspace.state.account"
            v-show="!workspace.state.revalidating"
            ref="closure"
            :key="'closure' + task.followup_id + task.version"
            :task="task"
            :account="workspace.state.account.id"
            :csrf="workspace.state.csrf"
            @updated="read"
            @restricted="restricted"
          />
        </template> </template
    ></template>
  </section>
</template>
<style scoped>
.followups {
  max-width: 1100px;
  display: grid;
  align-content: start;
  gap: 14px;
  overflow-wrap: anywhere;
}
.followups h1,
.followups h2,
.followups p {
  margin: 0;
}
.followups nav,
.tasks li {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.tasks {
  display: grid;
  gap: 12px;
}
.comparison {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(270px, 100%), 1fr));
  gap: 14px;
}
.followups button {
  width: fit-content;
}
.followups section {
  display: grid;
  gap: 12px;
}
.followups strong {
  color: var(--ct-brand);
}
</style>
