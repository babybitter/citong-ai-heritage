<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { workspace } from '../state/workspace.ts'
import {
  sopApi,
  templateDefinition,
  type SopAction,
  type SopDefinition,
  type SopDetail,
  type SopSummary,
} from '../services/sop-templates.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
import { createCommandRetry } from '../domain/inspection-workbench.ts'
import { registerNavigationGuard } from '../domain/navigation-guard.ts'
import SopStepForm from '../components/SopStepForm.vue'
import {
  roleNames,
  stepNames,
  outcomes,
  facts,
  values,
  evidenceNames,
} from '../domain/sop-labels.ts'

const route = useRoute(),
  router = useRouter(),
  ws = workspace.state
const project = computed(() => String(route.params.projectId)),
  target = computed(() => String(route.params.templateId ?? '')),
  version = computed(() => String(route.params.version ?? ''))
const scope = computed(() =>
  ws.context === 'ready' &&
  ws.capabilities?.project.id === project.value &&
  ws.capabilities.navigation_keys.includes('sop') &&
  ws.account &&
  !ws.revalidating
    ? [project.value, ws.account.id, ws.capabilities.authorization_version].join(':')
    : '',
)
const states = {
  draft: '草稿',
  in_review: '待复核',
  reviewed: '已复核',
  published: '已发布',
  disabled: '已停用',
}
const actionNames = {
  save: '另存修订',
  submit: '提交复核',
  approve: '签署复核',
  return: '退回',
  publish: '发布',
  disable: '停用',
}
const items = shallowRef<SopSummary[]>([]),
  doc = shallowRef<SopDetail | null>(null),
  examples = shallowRef<SopDefinition[]>([])
const cursor = ref<string | null>(null),
  canCreate = ref(false),
  editor = ref(''),
  draft = ref<SopDefinition | null>(null),
  rawMode = ref(false),
  editing = computed(() => draft.value !== null),
  reason = ref(''),
  impact = ref(''),
  notice = ref(''),
  error = ref(''),
  busy = ref(false)
const historyVersion = ref(''),
  comparison = shallowRef<Awaited<ReturnType<typeof sopApi.diff>> | null>(null)
const retry = createCommandRetry(),
  uncertain = ref<SopAction | 'create' | null>(null)
const stepTitles = computed(
  () => new Map(doc.value?.definition.steps.map((step) => [step.id, step.title])),
)
function stepLabel(id: string) {
  return `${stepTitles.value.get(id) ?? id}（${id}）`
}
function edgeLabel(edge: SopDefinition['steps'][number]['edges'][number], length: number) {
  if (!edge.when) return length === 1 ? '完成此步' : '其余取值'
  const rule = edge.when
  return `${facts[rule.fact]}${rule.op === 'eq' ? '为' : '不为'}「${values[rule.value] ?? rule.value}」`
}
let ctl = new AbortController()
const unsaved = computed(
  () => editing.value || !!reason.value || !!impact.value || !!uncertain.value,
)
const guard = registerNavigationGuard(
  () => !busy.value && (!unsaved.value || window.confirm('模板改动或操作说明尚未保存，确认离开？')),
  () => busy.value || unsaved.value,
)
function wipe() {
  ctl.abort()
  ctl = new AbortController()
  items.value = []
  doc.value = null
  examples.value = []
  cursor.value = null
  canCreate.value = false
  draft.value = null
  rawMode.value = false
  editor.value = ''
  uncertain.value = null
  retry.clear()
  reason.value = impact.value = notice.value = error.value = historyVersion.value = ''
  comparison.value = null
  busy.value = false
}
async function run(fn: (signal: AbortSignal) => Promise<void>) {
  if (!scope.value || busy.value) return
  const owner = ctl
  busy.value = true
  error.value = ''
  try {
    await fn(owner.signal)
  } catch (e) {
    if (!owner.signal.aborted) {
      if (e instanceof ApiFailure && [401, 403, 404].includes(e.status)) {
        wipe()
        if (e.status === 401) workspace.invalidateSession()
      }
      error.value =
        e instanceof ApiFailure
          ? failureFeedback(e).message
          : e instanceof Error
            ? e.message
            : '操作失败'
    }
  } finally {
    if (!owner.signal.aborted) busy.value = false
  }
}
async function load(more = false) {
  await run(async (s) => {
    if (target.value) {
      const x = await sopApi.read(project.value, target.value, version.value || null, s)
      if (!s.aborted) doc.value = x
    } else {
      const x = await sopApi.list(project.value, more ? cursor.value : null, s)
      if (!s.aborted) {
        items.value = more ? [...items.value, ...x.items] : x.items
        cursor.value = x.next_cursor
        canCreate.value = x.can_create
      }
    }
  })
}
function link(t?: string, v?: string) {
  return {
    name: v ? 'sop-version' : t ? 'sop-detail' : 'project-sop',
    params: {
      projectId: project.value,
      ...(t ? { templateId: t } : {}),
      ...(v ? { version: v } : {}),
    },
  }
}
function edit(d: SopDefinition) {
  draft.value = templateDefinition(d)
  rawMode.value = false
  error.value = ''
  notice.value = ''
}
function cancelEdit() {
  draft.value = null
  rawMode.value = false
  editor.value = ''
  reason.value = ''
  impact.value = ''
}
function toggleEditor() {
  error.value = notice.value = ''
  if (rawMode.value) {
    try {
      draft.value = templateDefinition(parsed())
    } catch {
      error.value = '请先校验或修正 JSON 的字段结构，再切换到步骤表单。当前输入已保留。'
      return
    }
  } else {
    editor.value = JSON.stringify(draft.value, null, 2)
  }
  rawMode.value = !rawMode.value
}
function parsed(): unknown {
  if (!rawMode.value) return draft.value
  try {
    return JSON.parse(editor.value)
  } catch {
    throw new Error('模板 JSON 语法有误，请核对引号、括号与逗号。')
  }
}
async function getExamples() {
  await run(async (s) => {
    const x = await sopApi.examples(project.value, s)
    if (!s.aborted) examples.value = x
  })
}
async function validate() {
  await run(async (s) => {
    const steps = await sopApi.validate(project.value, parsed(), ws.csrf!, s)
    if (!s.aborted) notice.value = `服务端校验通过，共 ${steps} 个步骤。`
  })
}
async function diff() {
  await run(async (s) => {
    const x = await sopApi.diff(
      project.value,
      target.value,
      historyVersion.value,
      doc.value!.version,
      s,
    )
    if (!s.aborted) comparison.value = x
  })
}
async function apply(action: SopAction | 'create') {
  if (!ws.csrf || version.value || !reason.value.trim() || !impact.value.trim()) return
  let destination = ''
  await run(async (s) => {
    const body = {
      reason: reason.value.trim(),
      impact_scope: impact.value.trim(),
      ...(doc.value ? { expected_version: doc.value.version } : {}),
      ...(['create', 'save'].includes(action) ? { definition: parsed() } : {}),
    }
    const key = retry.key(action, target.value || project.value, body)
    let result
    try {
      result = await sopApi.write(
        project.value,
        target.value || null,
        action,
        body,
        ws.csrf!,
        key,
        s,
      )
    } catch (e) {
      if (!s.aborted) {
        if (e instanceof ApiFailure && (e.status === 0 || e.status >= 500)) uncertain.value = action
        else {
          uncertain.value = null
          retry.clear()
        }
        if (e instanceof ApiFailure && e.status === 422 && 'definition' in body && ws.csrf) {
          try {
            await sopApi.validate(project.value, body.definition, ws.csrf, s)
          } catch (diagnostic) {
            if (diagnostic instanceof Error && !(diagnostic instanceof ApiFailure)) throw diagnostic
          }
        }
      }
      throw e
    }
    if (s.aborted) return
    retry.clear()
    uncertain.value = null
    reason.value = impact.value = editor.value = ''
    draft.value = null
    rawMode.value = false
    examples.value = []
    comparison.value = null
    if (!target.value) destination = result.template_id
    else {
      notice.value = '操作已记录。'
      doc.value = null
      const updated = await sopApi.read(project.value, target.value, null, s)
      if (!s.aborted) doc.value = updated
    }
  })
  if (destination) await router.push(link(destination))
}
watch(
  [draft, editor],
  () => {
    notice.value = ''
  },
  { deep: true, flush: 'sync' },
)
watch(
  () => [scope.value, target.value, version.value],
  () => {
    wipe()
    if (scope.value) void load()
  },
  { immediate: true, flush: 'sync' },
)
onBeforeUnmount(() => {
  guard()
  ctl.abort()
})
</script>
<template>
  <main class="sop">
    <header>
      <h1>SOP 模板管理</h1>
      <RouterLink
        v-if="scope && !busy"
        :to="{ name: 'sop-instances', params: { projectId: project } }"
        >实例进度与办理</RouterLink
      >
      <RouterLink v-if="target" :to="link()">返回模板列表</RouterLink>
    </header>
    <p v-if="!scope" role="status">当前项目未开放模板管理。</p>
    <template v-else>
      <p v-if="busy" role="status">正在处理…</p>
      <p v-if="error" role="alert">
        {{ error }} <button :disabled="busy || !!uncertain" @click="load()">重新读取</button>
      </p>
      <p v-if="notice" role="status">{{ notice }}</p>
      <template v-if="!target">
        <p v-if="!items.length && !busy && !error">当前没有可读模板。</p>
        <ul>
          <li v-for="row in items" :key="row.template_id">
            <RouterLink :to="link(row.template_id)">{{ row.name }}</RouterLink> ·
            {{ states[row.state] }} · 内容修订 {{ row.revision }} · 当前生效修订
            {{ row.active_revision || '无' }}
          </li>
        </ul>
        <button v-if="cursor" :disabled="busy" @click="load(true)">更多模板</button>
        <button v-if="canCreate && !editing" :disabled="busy" @click="getExamples">
          选择草案以创建模板
        </button>
        <button v-for="d in examples" v-show="!editing" :key="d.family" @click="edit(d)">
          {{ d.name }}
        </button>
      </template>
      <article v-if="doc">
        <h2>{{ doc.definition.name }}</h2>
        <p>
          {{ version ? '历史状态' : '当前状态' }}：{{ states[doc.state] }} · 记录 v{{
            doc.version
          }}
          · 内容修订 {{ doc.revision }} · {{ version ? '当时生效修订' : '当前生效修订' }}
          {{ doc.active_revision || '无' }}
        </p>
        <p>{{ doc.definition.applicable_scope }}</p>
        <p>专业范围 {{ doc.definition.professional_scope }}</p>
        <p>
          操作人 {{ doc.account_id }} · {{ new Date(doc.created_at).toLocaleString('zh-CN') }} ·
          {{ doc.reason }}
        </p>
        <p>影响范围 {{ doc.impact_scope }}</p>
        <p v-if="doc.action === 'publish'">
          本次发布时，原生效修订有
          {{ doc.affected_bindings }} 个已绑定实例。已有实例沿用绑定的内容修订。
        </p>
        <p v-else-if="doc.action === 'disable'">
          本次停用时，原生效修订有
          {{ doc.affected_bindings }} 个已绑定实例。已有实例保留原修订，停用期间暂停新绑定。
        </p>
        <p>入口步骤：{{ stepLabel(doc.definition.start) }}</p>
        <ol aria-label="模板步骤">
          <li v-for="step in doc.definition.steps" :key="step.id">
            <strong>{{ step.title }}</strong> · {{ stepNames[step.kind] }} ·
            {{ roleNames[step.owner] }} · {{ step.deadline_hours }} 小时
            <p>
              完成条件 {{ step.completion }} · 所需证据
              {{ step.required_evidence.map((x) => evidenceNames[x] || x).join('、') }}
            </p>
            <p>例外处置 {{ step.exception }}</p>
            <ul v-if="step.edges.length" :aria-label="`${step.title}的出口`">
              <li v-for="(edge, i) in step.edges" :key="i">
                {{ edgeLabel(edge, step.edges.length) }} → {{ stepLabel(edge.target) }}
              </li>
            </ul>
            <p v-if="step.outcome">终点类型：{{ outcomes[step.outcome] }}</p>
            <p v-if="step.resume_at">恢复入口：{{ stepLabel(step.resume_at) }}</p>
          </li>
        </ol>
        <label
          >历史记录版本 <input v-model="historyVersion" inputmode="numeric" pattern="[1-9][0-9]*"
        /></label>
        <template v-if="/^[1-9][0-9]*$/.test(historyVersion)">
          <RouterLink :to="link(target, historyVersion)">读取历史</RouterLink>
          <button :disabled="busy" @click="diff">与当前显示版本比较</button>
        </template>
        <p v-if="comparison">
          v{{ comparison.from_version }} → v{{ comparison.to_version }} · 修改步骤
          {{ comparison.changed_steps.join('、') || '无' }} · 修改字段
          {{ comparison.changed_fields.join('、') || '无' }}
        </p>
        <RouterLink v-if="version" :to="link(target)">返回当前版本</RouterLink>
        <button
          v-if="!version && !editing && doc.allowed_actions.includes('save')"
          :disabled="busy"
          @click="edit(doc.definition)"
        >
          编制新修订
        </button>
      </article>
      <form v-if="editing || doc?.allowed_actions.length" @submit.prevent>
        <fieldset :disabled="busy || !!uncertain">
          <legend>{{ editing ? '模板编制' : '状态操作' }}</legend>
          <template v-if="draft">
            <button type="button" @click="toggleEditor">
              {{ rawMode ? '使用步骤表单' : '编辑 JSON' }}
            </button>
            <label v-if="rawMode"
              >模板定义 JSON<textarea v-model="editor" rows="15" spellcheck="false" />
            </label>
            <SopStepForm v-else :draft="draft" />
            <button type="button" @click="validate">校验模板</button>
            <button type="button" @click="cancelEdit">取消编辑</button>
          </template>
          <label>操作理由<input v-model="reason" maxlength="2000" required /></label>
          <label>影响范围<input v-model="impact" maxlength="2000" required /></label>
          <button
            v-if="editing"
            :disabled="!reason.trim() || !impact.trim()"
            @click="apply(target ? 'save' : 'create')"
          >
            保存草稿
          </button>
          <template v-else
            ><button
              v-for="a in doc?.allowed_actions.filter((a) => a !== 'save')"
              :key="a"
              :disabled="!reason.trim() || !impact.trim()"
              @click="apply(a)"
            >
              {{ actionNames[a] }}
            </button></template
          >
        </fieldset>
        <button v-if="uncertain" :disabled="busy" @click="apply(uncertain)">
          用原请求核对结果
        </button>
      </form>
    </template>
  </main>
</template>
<style scoped>
.sop {
  display: grid;
  gap: 1rem;
  padding: clamp(1rem, 3vw, 2rem);
  overflow-wrap: anywhere;
}
.sop header,
.sop form {
  display: grid;
  gap: 0.6rem;
}
.sop article {
  background: var(--ct-surface);
  padding: 1rem;
  border: 1px solid var(--ct-border);
  border-radius: 0.7rem;
}
.sop li {
  padding-block: 0.4rem;
}
.sop li p {
  margin: 0.35rem 0;
}
.sop button,
.sop a {
  margin: 0.25rem;
  justify-self: start;
}
.sop button {
  padding: 0.5rem 0.7rem;
}
.sop fieldset,
.sop label {
  display: grid;
  gap: 0.45rem;
}
.sop fieldset {
  min-width: 0;
}
.sop textarea,
.sop input {
  width: 100%;
  box-sizing: border-box;
  font: inherit;
}
</style>
