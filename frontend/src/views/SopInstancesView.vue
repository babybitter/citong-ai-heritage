<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { workspace } from '../state/workspace.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
import { sopApi, type SopSummary } from '../services/sop-templates.ts'
import {
  instancesApi,
  instanceStates,
  instanceActions,
  subjectKinds,
  type Instance,
  type Action,
  type InstanceDetail,
} from '../services/sop-instances.ts'
import {
  evidenceNames,
  facts,
  values,
  stepNames,
  roleNames,
  outcomes,
} from '../domain/sop-labels.ts'
import { registerNavigationGuard } from '../domain/navigation-guard.ts'

const route = useRoute(),
  router = useRouter(),
  ws = workspace.state
const project = computed(() => String(route.params.projectId)),
  target = computed(() => String(route.params.instanceId || ''))
const scope = computed(() =>
  ws.context === 'ready' &&
  !ws.revalidating &&
  ws.capabilities?.navigation_keys.includes('sop') &&
  ws.capabilities.project.id === project.value &&
  ws.account
    ? [project.value, ws.account.id, ws.capabilities.authorization_version].join(':')
    : '',
)
const instances = shallowRef<Instance[]>([]),
  details = shallowRef<InstanceDetail | null>(null),
  templates = shallowRef<SopSummary[]>([])
const canCreate = ref(false),
  cursor = ref<string | null>(null),
  busy = ref(false),
  message = ref(''),
  mode = ref<Action | 'create' | ''>('')
const subjectKind = ref<keyof typeof subjectKinds>('inspection'),
  subjectId = ref(''),
  subjectVersion = ref('1'),
  templateId = ref('')
const reason = ref(''),
  opinion = ref(''),
  assignee = ref(''),
  outcome = ref('confirmed'),
  factValue = ref('')
const evidence = ref<{ kind: string; id: string; version: string }[]>([])
let ctl = new AbortController(),
  retry: { fingerprint: string; key: string } | null = null
const active = computed(() => details.value?.instance),
  current = computed(() =>
    details.value?.definition.steps.find((s) => s.id === active.value?.current),
  )
const branch = computed(() => current.value?.edges.find((e) => e.when)?.when?.fact)
const domain: Record<string, string[]> = {
  access: ['available', 'unreachable'],
  evidence: ['complete', 'missing'],
  feedback: ['received', 'missing'],
  decision: ['confirmed', 'supplement', 'escalate'],
  trend: ['persistent', 'uncertain', 'stable'],
}
const terminal = computed(
  () => active.value && ['completed', 'cancelled', 'escalated'].includes(active.value.status),
)
const unentered = computed(
  () =>
    details.value?.definition.steps.filter(
      (s) => !active.value?.steps.some((r) => r.step === s.id),
    ) || [],
)
const stateName = (key: string) =>
  instanceStates[key as keyof typeof instanceStates] || { pending: '未开始' }[key] || key
function bypassReason(step: string) {
  const d = details.value
  const prior = d?.replays.find(
    (r) =>
      r.target !== step &&
      d.definition.steps.find((s) => s.id === r.from)?.edges.some((e) => e.target === step),
  )
  if (prior) return '跳过 · ' + label(prior.from) + '已选择「' + label(prior.target) + '」'
  if (terminal.value) return '跳过 · 实例' + instanceStates[d!.instance.status]
  return '尚未进入'
}
const eventNames: Record<string, string> = {
  created: '建立实例',
  step_resumed: '恢复实例',
  step_retried: '重新调度',
  job_failed: '自动检查失败',
  reassigned: '人工改派',
  paused: '人工暂停',
  supplement_submitted: '提交补证',
  step_entered: '进入下一步',
  step_completed: '完成',
  step_returned: '退回',
  step_blocked: '受阻',
  step_escalated: '升级',
  step_failed: '检查失败',
  human_signed: '专家签认',
  human_reassigned: '改派',
  human_paused: '暂停',
  human_supplemented: '人工补证',
  human_escalated: '人工升级',
  resumed: '恢复',
  retried: '重新检查',
  cancelled: '取消',
  escalated: '升级',
}
const matchNames = {
  matched: '一致',
  different: '与历史结果不同',
  historical: '早期记录缺少规则版本',
  unsupported: '缺少对应版本的执行器',
}
const outcomeName = (s: string) => outcomes[s as keyof typeof outcomes] || values[s] || s
const label = (id: string) => details.value?.definition.steps.find((s) => s.id === id)?.title || id
const dirty = computed(
  () =>
    !!mode.value && !!(reason.value || opinion.value || subjectId.value || evidence.value.length),
)
const guard = registerNavigationGuard(
  () => !(mode.value && busy.value) && (!dirty.value || window.confirm('放弃尚未提交的步骤内容？')),
  () => dirty.value || busy.value,
)
function resetForm() {
  mode.value = ''
  reason.value = opinion.value = assignee.value = factValue.value = subjectId.value = ''
  subjectVersion.value = '1'
  outcome.value = 'confirmed'
  evidence.value = []
  retry = null
}
async function run(fn: (s: AbortSignal) => Promise<void>) {
  if (!scope.value || busy.value) return
  const s = ctl.signal
  busy.value = true
  message.value = ''
  try {
    await fn(s)
  } catch (e) {
    if (!s.aborted) {
      message.value =
        e instanceof ApiFailure
          ? failureFeedback(e).message
          : e instanceof Error
            ? e.message
            : '读取失败。'
      if (e instanceof ApiFailure && [401, 403, 404].includes(e.status)) {
        resetForm()
        details.value = null
        instances.value = []
        templates.value = []
        canCreate.value = false
        if (e.status === 401) workspace.invalidateSession()
      }
    }
  } finally {
    if (!s.aborted) busy.value = false
  }
}
async function read(s: AbortSignal) {
  const result = await instancesApi.read(project.value, target.value, s)
  if (!s.aborted) details.value = result
}
async function load(more = false) {
  await run(async (s) => {
    if (target.value) {
      await read(s)
      return
    }
    const result = await instancesApi.list(project.value, more ? cursor.value : null, s)
    if (!s.aborted) {
      instances.value = more ? [...instances.value, ...result.items] : result.items
      cursor.value = result.cursor
      canCreate.value = result.canCreate
    }
  })
}
function reload() {
  resetForm()
  void load()
}
function link(i?: string) {
  return { name: 'sop-instances', params: { projectId: project.value, instanceId: i || '' } }
}
watch(
  () => [scope.value, target.value],
  () => {
    ctl.abort()
    ctl = new AbortController()
    busy.value = false
    details.value = null
    instances.value = []
    templates.value = []
    cursor.value = null
    canCreate.value = false
    message.value = ''
    resetForm()
    if (scope.value) void load()
  },
  { immediate: true, flush: 'sync' },
)
onBeforeUnmount(() => {
  guard()
  ctl.abort()
})
async function createForm() {
  await run(async (s) => {
    let next: string | null = null
    const choices: SopSummary[] = []
    do {
      const p = await sopApi.list(project.value, next, s)
      choices.push(...p.items.filter((x) => x.active_revision !== null))
      next = p.next_cursor
    } while (next && !s.aborted)
    if (s.aborted) return
    templates.value = choices
    if (!choices.length) {
      message.value = '当前项目没有可用于建立实例的已发布模板。'
      return
    }
    resetForm()
    templateId.value = choices[0]!.template_id
    mode.value = 'create'
  })
}
function edit(op: Action) {
  resetForm()
  mode.value = op
}
function evidenceRow() {
  evidence.value.push({
    kind: current.value?.required_evidence[0] || 'observation',
    id: '',
    version: '',
  })
}
async function submit() {
  const action = mode.value
  if (!action || !ws.csrf) return
  let open = ''
  await run(async (s) => {
    const row = active.value,
      last = row?.steps.at(-1)
    const refs = evidence.value.map((e) => ({
      evidence_kind: e.kind,
      ref_id: e.id.trim(),
      ref_version: e.version.trim() || null,
    }))
    const body: Record<string, unknown> = { reason: reason.value.trim() }
    if (action === 'create')
      Object.assign(body, {
        template_id: templateId.value,
        subject_kind: subjectKind.value,
        subject_id: subjectId.value.trim(),
        subject_version: subjectVersion.value,
      })
    else if (row && last) {
      body.expected_version = row.version
      if (action === 'advance')
        Object.assign(body, {
          evidence_refs: refs,
          facts: branch.value ? { [branch.value]: factValue.value } : {},
        })
      if (action.startsWith('human_'))
        Object.assign(body, {
          expected_human_token: last.humanToken,
          opinion: opinion.value.trim(),
        })
      if (action === 'human_sign')
        Object.assign(body, { decision_outcome: outcome.value, evidence_refs: refs })
      if (action === 'human_supplement') body.evidence_refs = refs
      if (action === 'human_reassign') body.target_assignee_account_id = assignee.value.trim()
    } else return
    const fingerprint = JSON.stringify([scope.value, target.value, action, body])
    if (!retry || retry.fingerprint !== fingerprint)
      retry = { fingerprint, key: crypto.randomUUID() }
    const result = await instancesApi.write(
      project.value,
      target.value || null,
      action,
      body,
      ws.csrf,
      retry.key,
      s,
    )
    if (s.aborted) return
    resetForm()
    if (action === 'create') {
      open = result.id
      return
    }
    details.value = null
    await read(s)
  })
  if (open && scope.value) await router.push(link(open))
}
</script>
<template>
  <main class="instances">
    <header>
      <h1>SOP 实例进度</h1>
      <RouterLink :to="{ name: 'project-sop', params: { projectId: project } }"
        >模板管理</RouterLink
      >
      <RouterLink v-if="target" :to="link()">返回实例列表</RouterLink>
    </header>
    <p v-if="!scope" role="status">当前项目未开放 SOP。</p>
    <template v-else>
      <p v-if="busy" role="status">正在处理…</p>
      <p v-if="message" role="alert">
        {{ message }} <button :disabled="busy" @click="reload">重新读取</button>
      </p>
      <template v-if="!target">
        <button v-if="canCreate && !mode" :disabled="busy" @click="createForm">建立实例</button>
        <ul>
          <li v-for="item in instances" :key="item.id">
            <RouterLink :to="link(item.id)"
              >{{ subjectKinds[item.subjectKind] }} · {{ item.subject }}</RouterLink
            >
            · {{ instanceStates[item.status] }} · 实例 v{{ item.version }} · 模板修订
            {{ item.revision }}
          </li>
        </ul>
        <p v-if="!instances.length && !busy && !message">当前项目没有实例。</p>
        <button v-if="cursor" :disabled="busy" @click="load(true)">更多实例</button>
      </template>
      <article v-if="active && details">
        <h2>{{ details.definition.name }} · {{ instanceStates[active.status] }}</h2>
        <p>实例 {{ active.id }} / v{{ active.version }} · 固定模板修订 {{ active.revision }}</p>
        <p>
          {{ subjectKinds[active.subjectKind] }} {{ active.subject }} / v{{ active.subjectVersion }}
        </p>
        <p v-if="active.reason">当前原因 · {{ outcomeName(active.reason) }}</p>
        <h3>执行步骤</h3>
        <ol>
          <li v-for="step in active.steps" :key="step.generation">
            {{ label(step.step) }} ·
            {{ stepNames[details.definition.steps.find((s) => s.id === step.step)!.kind] }} ·
            {{ stateName(step.status) }}
            <span v-if="step.assignee"> · 办理账号 {{ step.assignee }}</span>
            <span v-if="step.decision"> · {{ step.decision }}</span>
            <ul v-if="step.refs.length">
              <li v-for="refItem in step.refs" :key="refItem.kind + refItem.id">
                {{ evidenceNames[refItem.kind] || refItem.kind }} {{ refItem.id
                }}<span v-if="refItem.version"> / v{{ refItem.version }}</span>
              </li>
            </ul>
          </li>
        </ol>
        <ul v-if="unentered.length" aria-label="未进入步骤">
          <li v-for="s in unentered" :key="s.id">{{ s.title }} · {{ bypassReason(s.id) }}</li>
        </ul>
        <p v-if="active.job">自动检查任务 {{ active.job }}</p>
        <div v-if="!mode" class="actions">
          <button v-for="op in details.actions" :key="op" :disabled="busy" @click="edit(op)">
            {{ instanceActions[op] }}
          </button>
          <button :disabled="busy" @click="reload">刷新进度</button>
        </div>
      </article>
      <form v-if="mode" @submit.prevent="submit">
        <h3>{{ mode === 'create' ? '建立实例' : instanceActions[mode] }}</h3>
        <template v-if="mode === 'create'">
          <label
            >已发布模板<select v-model="templateId" required>
              <option v-for="t in templates" :key="t.template_id" :value="t.template_id">
                {{ t.name }} · 修订 {{ t.active_revision }}
              </option>
            </select></label
          >
          <label
            >业务类型<select v-model="subjectKind">
              <option v-for="(name, k) in subjectKinds" :value="k" :key="k">{{ name }}</option>
            </select></label
          >
          <label>业务对象编号<input required v-model.trim="subjectId" maxlength="36" /></label>
          <label
            >业务对象版本<input required v-model.trim="subjectVersion" pattern="[1-9][0-9]*"
          /></label>
        </template>
        <label v-if="mode === 'advance' && branch"
          >{{ facts[branch]
          }}<select v-model="factValue" required>
            <option value="" disabled>请选择</option>
            <option v-for="v in domain[branch]" :value="v" :key="v">{{ values[v] }}</option>
          </select></label
        >
        <label v-if="mode === 'human_sign'"
          >签认决定<select v-model="outcome">
            <option v-for="v in ['confirmed', 'supplement', 'escalate']" :value="v" :key="v">
              {{ values[v] }}
            </option>
          </select></label
        >
        <label v-if="mode === 'human_reassign'"
          >接收专家账号编号<input v-model.trim="assignee" required maxlength="36"
        /></label>
        <fieldset v-if="['advance', 'human_supplement', 'human_sign'].includes(mode)">
          <legend>步骤证据</legend>
          <p>
            模板要求 · {{ current?.required_evidence.map((k) => evidenceNames[k] || k).join('、') }}
          </p>
          <div v-for="(e, index) in evidence" :key="index" class="evidence">
            <label
              >证据类别<select v-model="e.kind">
                <option v-for="(name, k) in evidenceNames" :key="k" :value="k">{{ name }}</option>
              </select></label
            >
            <label>证据编号<input v-model.trim="e.id" required maxlength="36" /></label>
            <label>引用版本<input v-model.trim="e.version" pattern="[1-9][0-9]*" /></label>
            <button type="button" @click="evidence.splice(index, 1)">移除</button>
          </div>
          <button type="button" :disabled="evidence.length >= 32" @click="evidenceRow">
            添加证据
          </button>
        </fieldset>
        <label v-if="mode.startsWith('human_')"
          >办理意见<textarea v-model.trim="opinion" maxlength="2000" required />
        </label>
        <label>操作理由<textarea v-model.trim="reason" maxlength="2000" required /></label>
        <div class="actions">
          <button :disabled="busy || (mode === 'human_supplement' && !evidence.length)">
            确认提交</button
          ><button type="button" :disabled="busy" @click="resetForm">放弃编辑</button>
        </div>
      </form>
      <template v-if="details">
        <h3>规则回放</h3>
        <p v-if="!details.replays.length">尚无已执行的转移规则。</p>
        <ol>
          <li v-for="r in details.replays" :key="r.event">
            {{ label(r.from) }} → {{ label(r.target) }} · {{ matchNames[r.verdict] }}
            <span v-if="r.version">
              · {{ r.version }} · {{ r.predicate ? '命中条件' : '默认出口' }}</span
            >
            <span v-for="[k, v] in r.facts" :key="k">
              · {{ facts[k as keyof typeof facts] || k }} {{ values[v!] || v }}</span
            >
          </li>
        </ol>
        <h3>办理记录</h3>
        <ul>
          <li v-for="e in details.events" :key="e.id">
            {{ new Date(e.at).toLocaleString('zh-CN') }} · {{ eventNames[e.type] || e.type }} ·
            {{ label(e.step) }} ·
            {{ e.actor ? '办理账号 ' + e.actor : e.job ? '后台任务 ' + e.job : '系统'
            }}<span v-if="e.reason"> · {{ e.reason }}</span>
          </li>
        </ul>
        <p v-for="h in details.decisions" :key="h.id">
          {{ new Date(h.at).toLocaleString('zh-CN') }} · {{ h.actor }} · {{ h.opinion }} ·
          {{ h.reason }}
        </p>
      </template>
    </template>
  </main>
</template>
<style scoped>
.instances {
  display: grid;
  gap: 0.8rem;
  max-width: 74rem;
  margin: auto;
  padding: 1.5rem;
  overflow-wrap: anywhere;
}
.instances header,
.actions,
.evidence {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  flex-wrap: wrap;
}
.instances h1 {
  margin-right: auto;
}
.instances h2,
.instances h3 {
  margin-bottom: 0.3rem;
}
.instances form,
.instances label,
.instances fieldset {
  display: grid;
  gap: 0.5rem;
}
.instances form {
  max-width: 52rem;
}
.instances li {
  margin: 0.35rem 0;
}
.instances button,
.instances select,
.instances input,
.instances textarea {
  font: inherit;
}
</style>
