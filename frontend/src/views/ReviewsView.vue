<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { workspace } from '../state/workspace.ts'
import { ApiFailure, failureFeedback, UUID } from '../services/transport.ts'
import { reviewStateNames, reviewWorkbenchApi } from '../services/review-workbench.ts'
import type { Review, Action } from '../services/review-workbench.ts'
import { createCursorPager } from '../domain/async-resource.ts'
import { registerNavigationGuard } from '../domain/navigation-guard.ts'
import ReviewSourcePane from '../components/reviews/ReviewSourcePane.vue'
const route = useRoute(),
  router = useRouter(),
  state = workspace.state,
  api = reviewWorkbenchApi
const scope = computed(() =>
  state.sessionState === 'authenticated' &&
  state.context === 'ready' &&
  state.account &&
  state.capabilities?.navigation_keys.includes('reviews') &&
  state.capabilities.project.id === route.params.projectId
    ? [
        state.account.id,
        state.account.actor_subject_id,
        state.capabilities.project.id,
        state.capabilities.authorization_version,
      ].join(':')
    : '',
)
const project = computed(() => state.capabilities?.project.id ?? '')
const pager = createCursorPager(
  (p, cursor, signal) => api.list(p, cursor, signal),
  (v) => v.review_id,
)
const review = shallowRef<Review | null>(null),
  decision = shallowRef<Awaited<ReturnType<typeof api.decision>>>(null)
const filter = ref('all'),
  sourceIndex = ref(0),
  readable = ref(false),
  pending = ref(false),
  notice = ref(''),
  error = shallowRef<unknown>(null)
const form = ref({
  outcome: 'confirmed',
  opinion: '',
  reason: '',
  point: '',
  requirement: '',
  expert: '',
  professionalScope: '',
  until: '',
})
const blank = () => ({
  outcome: 'confirmed',
  opinion: '',
  reason: '',
  point: '',
  requirement: '',
  expert: '',
  professionalScope: '',
  until: '',
})
const activeCandidate = ref('')
function appendVisualReference(value: string) {
  const next = [form.value.opinion.trim(), value].filter(Boolean).join('\n')
  if (next.length > 2000) {
    notice.value = '加入来源后会超过意见长度，请先缩短现有意见。'
    return
  }
  form.value.opinion = next
}
const risk = ref<{
  observation_id: string
  observation_version: string
  candidate_id: string | null
  assessment: string
  risk_opinion: string
  basis: string
  change_description: string
} | null>(null)
const coverage = ref<Record<string, { coverage: 'covered' | 'limited'; basis: string }>>({})
const dirty = computed(
  () =>
    !!risk.value ||
    Object.keys(coverage.value).length > 0 ||
    JSON.stringify(form.value) !== JSON.stringify(blank()),
)
const oldVersion = ref(''),
  uncertain = ref(false)
let commandRetry: { action: Action; body: object; key: string; record: Review } | null = null
let active: AbortController | null = null
const visible = computed(
  () =>
    pager.state.data?.items.filter(
      (item) => filter.value === 'all' || item.state === filter.value,
    ) ?? [],
)
const sources = computed(() => [
  ...new Map(
    (review.value?.sources ?? []).map((s) => [s.observation_id + ':' + s.observation_version, s]),
  ).values(),
])
const source = computed(() => sources.value[sourceIndex.value])
const historical = computed(() => route.name === 'review-version')
const own = computed(
  () =>
    review.value?.expert_account_id === state.account?.id &&
    review.value?.expert_actor_id === state.account?.actor_subject_id,
)
const editable = computed(
  () =>
    !!scope.value && !historical.value && !state.revalidating && !pending.value && !uncertain.value,
)
const manager = computed(() => state.capabilities?.navigation_keys.includes('members') ?? false)
function clearForm() {
  coverage.value = {}
  risk.value = null
  activeCandidate.value = ''
  form.value = blank()
  oldVersion.value = ''
  commandRetry = null
  uncertain.value = false
}
function deny(failure: ApiFailure) {
  active?.abort()
  review.value = decision.value = null
  pager.reset('')
  readable.value = false
  clearForm()
  error.value = failure
  if (failure.status === 401) workspace.invalidateSession()
}
function failed(failure: unknown) {
  if (failure instanceof ApiFailure && [401, 403, 404].includes(failure.status)) {
    deny(failure)
    return
  }
  error.value = failure
}
async function next() {
  if (!(await pager.next()) && pager.state.error) failed(pager.state.error)
}
async function read(keep = false) {
  if (!scope.value) return
  const id = route.params.reviewId
  if (typeof id !== 'string') {
    pager.reset(project.value)
    await next()
    return
  }
  active?.abort()
  const controller = new AbortController()
  active = controller
  pending.value = true
  const previous = review.value
  try {
    const item = await api.detail(
      project.value,
      id,
      historical.value ? String(route.params.version) : undefined,
      controller.signal,
    )
    const opinion = await api.decision(project.value, item, controller.signal)
    if (controller.signal.aborted) return
    if (!keep) clearForm()
    if (keep && previous && previous.version !== item.version && dirty.value)
      oldVersion.value = previous.version
    review.value = item
    decision.value = opinion
    sourceIndex.value = 0
    readable.value = false
    error.value = null
  } catch (failure) {
    if (!controller.signal.aborted) failed(failure)
  } finally {
    if (active === controller) {
      active = null
      pending.value = false
    }
  }
}
watch(
  () => [scope.value, route.name, route.params.reviewId, route.params.version],
  () => {
    active?.abort()
    active = null
    pending.value = false
    review.value = decision.value = null
    pager.reset('')
    clearForm()
    error.value = null
    notice.value = ''
    readable.value = false
    if (scope.value) void read()
  },
  { immediate: true, flush: 'sync' },
)
watch(
  () => state.revalidating,
  (checking) => {
    if (checking) readable.value = false
    else if (scope.value && !pending.value && !uncertain.value) void read(true)
  },
)
function link(id?: string, v?: string) {
  return {
    name: id ? (v ? 'review-version' : 'review-detail') : 'project-reviews',
    params: {
      projectId: project.value,
      ...(id ? { reviewId: id } : {}),
      ...(v ? { version: v } : {}),
    },
  }
}
const unregister = registerNavigationGuard(
  () =>
    !scope.value ||
    (!pending.value && (!dirty.value || window.confirm('还有未提交的复核输入，确定离开吗？'))),
  () => dirty.value || pending.value,
)
onBeforeUnmount(() => {
  active?.abort()
  pager.dispose()
  unregister()
})
function sourceChange(event: Event) {
  activeCandidate.value = ''
  sourceIndex.value = Number((event.target as HTMLSelectElement).value)
  readable.value = false
}
function addRisk() {
  if (!source.value) return
  risk.value = {
    observation_id: source.value.observation_id,
    observation_version: source.value.observation_version,
    candidate_id: activeCandidate.value || null,
    assessment: 'undetermined',
    risk_opinion: '',
    basis: '',
    change_description: '',
  }
}
function acknowledgeVersion() {
  oldVersion.value = ''
  notice.value = '已核对当前版本，原输入保留。'
}
async function execute(action: Action, retry = false) {
  const item = review.value,
    csrf = state.csrf
  if (
    !scope.value ||
    !item ||
    !csrf ||
    pending.value ||
    state.revalidating ||
    historical.value ||
    oldVersion.value
  )
    return
  const f = form.value
  if (!retry) {
    if (uncertain.value) return
    if (!f.reason.trim()) {
      notice.value = '请填写本次操作的理由。'
      return
    }
    const b: Record<string, unknown> = { expected_version: item.version, reason: f.reason.trim() }
    if (['decisions', 'request-evidence'].includes(action)) {
      if (!readable.value || !f.opinion.trim()) {
        notice.value = '请读取对应证据并填写复核意见。'
        return
      }
      b.opinion = f.opinion.trim()
      if (action === 'decisions') {
        b.outcome = f.outcome
        const statements = Object.entries(coverage.value).map(([point_id, s]) => ({
          point_id,
          coverage: s.coverage,
          basis: s.basis.trim(),
        }))
        if (statements.some((s) => !s.basis)) {
          notice.value = '请填写各点位的覆盖核对依据。'
          return
        }
        if (statements.length) b.coverage_statements = statements
        if (risk.value) {
          const h = risk.value
          if (
            !h.risk_opinion.trim() ||
            !h.basis.trim() ||
            (h.assessment === 'false_positive') !== (f.outcome === 'false_positive')
          ) {
            notice.value = '请填写人工风险意见和依据，并核对误报决定。'
            return
          }
          b.risk_opinions = [
            {
              ...h,
              risk_opinion: h.risk_opinion.trim(),
              basis: h.basis.trim(),
              change_description: h.change_description.trim() || null,
            },
          ]
        }
      } else {
        if (!f.point || !f.requirement.trim()) {
          notice.value = '请选择补拍点位并填写具体要求。'
          return
        }
        b.missing_items = [{ point_id: f.point, requirement: f.requirement.trim() }]
      }
    }
    if (action === 'second-opinion') {
      if (
        !UUID.test(f.expert) ||
        !f.professionalScope.trim() ||
        !f.until ||
        !Number.isFinite(Date.parse(f.until))
      ) {
        notice.value = '请填写接手专家账号 ID、专业范围与有效截止时间。'
        return
      }
      Object.assign(b, {
        expert_account_id: f.expert,
        professional_scope: f.professionalScope.trim(),
        valid_until: new Date(f.until).toISOString(),
      })
    }
    commandRetry = { action, body: b, key: crypto.randomUUID(), record: item }
  }
  const cmd = commandRetry
  if (!cmd) return
  const controller = new AbortController()
  active = controller
  pending.value = true
  error.value = null
  notice.value = ''
  try {
    const result = await api.command(
      project.value,
      cmd.record,
      cmd.action,
      cmd.body,
      csrf,
      cmd.key,
      controller.signal,
    )
    if (controller.signal.aborted) return
    clearForm()
    pending.value = false
    notice.value = '服务端已保存 · ' + reviewStateNames[result.state]
    if (result.review_id !== item.review_id) await router.push(link(result.review_id))
    else await read()
  } catch (failure) {
    if (controller.signal.aborted) return
    if (
      failure instanceof ApiFailure &&
      (failure.status === 0 || failure.status >= 500 || failure.status === 429)
    ) {
      uncertain.value = true
      notice.value = '尚未确认操作结果，请使用原请求核对。'
      error.value = failure
    } else if (failure instanceof ApiFailure && failure.status === 409) {
      uncertain.value = false
      commandRetry = null
      notice.value = '提交发生冲突，已保留本次输入。请核对服务端当前版本。'
      oldVersion.value = item.version
      error.value = failure
      await read(true)
    } else {
      uncertain.value = false
      commandRetry = null
      failed(failure)
    }
  } finally {
    if (active === controller) {
      active = null
      pending.value = false
    }
  }
}
</script>
<template>
  <section class="reviews">
    <h1>专家证据复核工作台</h1>
    <p v-if="!scope">当前项目未开放专家复核入口。</p>
    <template v-else-if="!state.revalidating">
      <p v-if="notice" role="status">{{ notice }}</p>
      <p v-if="error" role="alert">
        {{ failureFeedback(error).message }}
        <button type="button" :disabled="pending || uncertain" @click="read(true)">
          核对服务端记录
        </button>
      </p>
      <template v-if="!route.params.reviewId">
        <label
          >复核状态<select v-model="filter">
            <option value="all">全部已载入状态</option>
            <option v-for="(name, key) in reviewStateNames" :key="key" :value="key">
              {{ name }}
            </option>
          </select></label
        >
        <p v-if="pager.state.pending" role="status">正在读取队列…</p>
        <p v-else-if="!visible.length">当前没有符合筛选的可读复核。</p>
        <ul>
          <li v-for="row in visible" :key="row.review_id">
            <RouterLink :to="link(row.review_id)"
              >{{ row.kind === 'inspection' ? '巡检复核' : '关系指令复核' }} ·
              {{ row.review_id }}</RouterLink
            >
            · {{ reviewStateNames[row.state] }} · v{{ row.version }}
          </li>
        </ul>
        <button
          v-if="pager.state.data?.next_cursor"
          type="button"
          :disabled="pager.state.pending"
          @click="next"
        >
          继续读取队列
        </button>
      </template>
      <template v-else>
        <RouterLink :to="link()">返回复核队列</RouterLink>
        <p v-if="pending" role="status">正在核对服务端…</p>
        <template v-if="review">
          <header>
            <h2>
              {{ review.kind === 'inspection' ? '巡检' : '关系指令' }}复核 ·
              {{ reviewStateNames[review.state] }}
            </h2>
            <p>
              {{ review.review_id }} · {{ historical ? '历史版本' : '当前版本' }} v{{
                review.version
              }}
            </p>
            <p>
              责任专家 {{ review.expert_account_id }} · {{ review.professional_scope }} ·
              {{ review.reason }}
            </p>
            <RouterLink
              v-if="BigInt(review.version) > 1n"
              :to="link(review.review_id, String(BigInt(review.version) - 1n))"
              >读取上一个版本</RouterLink
            >
            <RouterLink v-if="historical" :to="link(review.review_id)">读取当前版本</RouterLink>
            <RouterLink
              v-if="review.predecessor_review_id && review.predecessor_version"
              :to="link(review.predecessor_review_id, review.predecessor_version)"
              >查看争议前驱与原决定</RouterLink
            >
          </header>
          <section v-if="decision">
            <h3>已保存的专业意见 · {{ reviewStateNames[decision.outcome] }}</h3>
            <p>{{ decision.opinion }}</p>
            <p>理由：{{ decision.reason }}</p>
            <p>签认版本 v{{ decision.version }} · {{ decision.created_at }}</p>
            <ul>
              <li v-for="m in decision.missing" :key="m.point_id">
                {{ m.point_id }} · {{ m.requirement }}
              </li>
            </ul>
          </section>
          <label
            >证据来源<select :value="sourceIndex" @change="sourceChange">
              <option
                v-for="(s, i) in sources"
                :key="s.observation_id + ':' + s.observation_version"
                :value="i"
              >
                {{ s.observation_id }} · v{{ s.observation_version }} · 点位 {{ s.point_id }}
              </option>
            </select></label
          >
          <ReviewSourcePane
            v-if="source && state.csrf"
            :key="
              [
                scope,
                review.review_id,
                review.version,
                source.observation_id,
                source.observation_version,
              ].join(':')
            "
            :project="project"
            :review="review"
            :source="source"
            :csrf="state.csrf"
            :writable="editable && own && review.state === 'in_review'"
            :current="!historical"
            @adopt-visual="appendVisualReference"
            @denied="deny"
            @readable="readable = $event"
            @candidate="activeCandidate = $event"
          />
          <section v-if="!historical" class="decision">
            <h3>复核操作</h3>
            <p v-if="oldVersion">
              本次输入基于 v{{ oldVersion }}，当前为 v{{ review.version }}。<button
                type="button"
                :disabled="pending"
                @click="acknowledgeVersion"
              >
                核对后保留输入
              </button>
            </p>
            <button
              v-if="uncertain"
              type="button"
              :disabled="pending"
              @click="commandRetry && execute(commandRetry.action, true)"
            >
              用原请求核对
            </button>
            <fieldset :disabled="!editable || !!oldVersion">
              <label>操作理由<textarea v-model="form.reason" maxlength="2000" /></label>
              <button
                v-if="own && review.state === 'assigned'"
                type="button"
                @click="execute('accept')"
              >
                受理这项复核
              </button>
              <template v-if="own && review.state === 'in_review'">
                <label
                  >专业意见或纠正后的描述<textarea v-model="form.opinion" maxlength="2000" />
                </label>
                <label
                  >决定<select v-model="form.outcome">
                    <option value="confirmed">采纳</option>
                    <option v-if="review.kind === 'inspection'" value="corrected">纠正描述</option>
                    <option value="false_positive">驳回为误报</option>
                  </select></label
                >
                <fieldset v-if="review.kind === 'inspection' && source">
                  <legend>当前点位的计划覆盖核对</legend>
                  <button
                    type="button"
                    v-if="!coverage[source.point_id]"
                    :disabled="!readable"
                    @click="coverage[source.point_id] = { coverage: 'covered', basis: '' }"
                  >
                    记录点位覆盖
                  </button>
                  <template v-else
                    ><label
                      >覆盖情况<select v-model="coverage[source.point_id]!.coverage">
                        <option value="covered">要求范围已完成</option>
                        <option value="limited">覆盖受限</option>
                      </select></label
                    >
                    <label
                      >核对依据<textarea
                        v-model="coverage[source.point_id]!.basis"
                        maxlength="2000"
                      />
                    </label>
                    <button type="button" @click="delete coverage[source.point_id]">
                      取消本项核对
                    </button>
                  </template>
                </fieldset>
                <button v-if="!risk" type="button" :disabled="!readable" @click="addRisk">
                  为当前观察添加人工风险意见
                </button>
                <section v-else aria-label="人工风险意见">
                  <p>
                    观察 {{ risk.observation_id }} · v{{ risk.observation_version }}
                    <span v-if="risk.candidate_id">· 候选 {{ risk.candidate_id }}</span>
                  </p>
                  <label
                    >人工判断<select v-model="risk.assessment">
                      <option value="undetermined">尚不确定</option>
                      <option value="needs_retest">待复测</option>
                      <option value="confirmed_issue">确认所记录的问题</option>
                      <option value="false_positive">判为误报</option>
                    </select></label
                  >
                  <label
                    >人工风险意见<textarea v-model="risk.risk_opinion" maxlength="2000" /></label
                  ><label>专业依据<textarea v-model="risk.basis" maxlength="2000" /></label>
                  <label
                    >人工变化描述（可选）<textarea
                      v-model="risk.change_description"
                      maxlength="2000"
                    /></label
                  ><button type="button" @click="risk = null">移除此条未签风险意见</button>
                </section>
                <button type="button" :disabled="!readable" @click="execute('decisions')">
                  签认并保存意见
                </button>
                <template v-if="review.kind === 'inspection'">
                  <label
                    >补拍点位<select v-model="form.point">
                      <option value="">选择点位</option>
                      <option
                        v-for="p in [...new Set(sources.map((s) => s.point_id))]"
                        :key="p"
                        :value="p"
                      >
                        {{ p }}
                      </option>
                    </select></label
                  >
                  <label>具体补证要求<input v-model="form.requirement" maxlength="400" /></label>
                  <button type="button" :disabled="!readable" @click="execute('request-evidence')">
                    退回补证
                  </button>
                </template>
              </template>
              <button
                v-if="['confirmed', 'corrected', 'false_positive'].includes(review.state)"
                type="button"
                @click="execute('disputes')"
              >
                登记异议
              </button>
              <template v-if="manager && review.state === 'disputed'">
                <label>第二位专家账号 ID<input v-model="form.expert" /></label
                ><label>专业范围<input v-model="form.professionalScope" maxlength="128" /></label>
                <label>任命截止时间<input v-model="form.until" type="datetime-local" /></label>
                <button type="button" @click="execute('second-opinion')">分派第二意见</button>
              </template>
            </fieldset>
          </section>
        </template>
      </template>
    </template>
  </section>
</template>
<style scoped>
.reviews {
  max-width: 1120px;
  margin: auto;
  min-width: 0;
  overflow-wrap: anywhere;
}
header,
.decision,
.reviews > section {
  margin-block: 1rem;
  padding: clamp(12px, 2vw, 22px);
  background: var(--ct-surface);
  border: 1px solid var(--ct-border);
  border-radius: 10px;
}
header a {
  margin-right: 1rem;
}
label {
  display: grid;
  gap: 0.35rem;
  margin-block: 0.5rem;
}
input,
select,
textarea {
  max-width: 100%;
  min-width: 0;
  padding: 0.5rem;
  font: inherit;
  box-sizing: border-box;
}
fieldset {
  display: grid;
  gap: 0.55rem;
  border: none;
  margin: 0;
  padding: 0;
  min-width: 0;
}
button {
  justify-self: start;
  padding: 0.5rem 0.7rem;
}
ul {
  padding-left: 1.25rem;
}
li {
  margin-block: 0.45rem;
}
</style>
