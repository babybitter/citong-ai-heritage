<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { workspace } from '../state/workspace.ts'
import { registerNavigationGuard } from '../domain/navigation-guard.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
import { citationInput, reportApi, reportStates } from '../services/reports.ts'
import { knowledgeApi } from '../services/knowledge.ts'
import { measurementLimits } from '../services/measurement.ts'
import ReportBatches from '../components/ReportBatches.vue'
import type {
  Change,
  Generate,
  ReportDetails,
  ReportEntry,
  ReportText,
} from '../services/reports.ts'
import { reviewWorkbenchApi, reviewStateNames } from '../services/review-workbench.ts'

const route = useRoute(),
  router = useRouter(),
  state = workspace.state
const project = computed(() =>
  state.sessionState === 'authenticated' &&
  state.context === 'ready' &&
  state.capabilities?.project.id === route.params.projectId &&
  state.capabilities.navigation_keys.includes('reports')
    ? state.capabilities.project.id
    : '',
)
const identity = computed(() =>
  typeof route.params.reportId === 'string' ? route.params.reportId : null,
)
const revision = computed(() =>
  typeof route.params.version === 'string' ? route.params.version : undefined,
)
const published = computed(() => route.query.published === '1')
const doc = shallowRef<ReportDetails | null>(null),
  entries = shallowRef<ReportEntry[]>([]),
  history = shallowRef<ReportEntry[]>([])
const next = ref<string | null>(null),
  older = ref<string | null>(null),
  busy = ref(false),
  error = ref(''),
  notice = ref(''),
  reason = ref('')
const editor = ref(false),
  dirty = ref(false),
  sourceId = ref(''),
  sourceVersion = ref(''),
  choices = shallowRef<Awaited<ReturnType<typeof reviewWorkbenchApi.list>>['items']>([]),
  reviewCursor = ref<string | null>(null)
const empty = (): ReportText => ({
  title: '',
  scope: '',
  audience: '',
  body: '',
  limitations: '',
  citations: [],
})
const form = reactive<ReportText>(empty())
type KnowledgeHit = Awaited<ReturnType<typeof knowledgeApi.search>>['items'][number]
const citationQuery = ref(''),
  citationFeedback = ref(''),
  citationHits = shallowRef<KnowledgeHit[]>([])
const pending = shallowRef<{ report: string | null; body: Generate | Change; key: string } | null>(
  null,
)
let job: AbortController | null = null
function clear() {
  job?.abort()
  job = null
  busy.value = false
  doc.value = null
  entries.value = []
  history.value = []
  older.value = next.value = null
  error.value = notice.value = reason.value = sourceId.value = sourceVersion.value = ''
  editor.value = dirty.value = false
  choices.value = []
  citationQuery.value = citationFeedback.value = ''
  citationHits.value = []
  reviewCursor.value = null
  pending.value = null
  Object.assign(form, empty())
}
async function run(work: (signal: AbortSignal) => Promise<void>) {
  if (busy.value || !project.value || state.revalidating) return
  const own = new AbortController()
  job = own
  busy.value = true
  error.value = ''
  try {
    await work(own.signal)
  } catch (e) {
    if (!own.signal.aborted) {
      if (e instanceof ApiFailure && [401, 403, 404].includes(e.status)) clear()
      error.value =
        e instanceof ApiFailure
          ? failureFeedback(e).message + (e.requestId ? ' · ' + e.requestId : '')
          : e instanceof Error
            ? e.message
            : '操作未完成。'
    }
  } finally {
    if (job === own) {
      busy.value = false
      job = null
    }
  }
}
async function load(more = false) {
  await run(async (signal) => {
    if (identity.value) {
      const [item, page] = await Promise.all([
        reportApi.read(project.value, identity.value, revision.value, published.value, signal),
        reportApi.history(
          project.value,
          identity.value,
          published.value,
          more ? older.value : null,
          signal,
        ),
      ])
      signal.throwIfAborted()
      doc.value = item
      history.value = more ? [...history.value, ...page.items] : page.items
      older.value = page.next_cursor
    } else {
      const page = await reportApi.list(
        project.value,
        published.value,
        more ? next.value : null,
        signal,
      )
      signal.throwIfAborted()
      entries.value = more ? [...entries.value, ...page.items] : page.items
      next.value = page.next_cursor
    }
  })
}
watch(
  () => [
    project.value,
    state.account?.id,
    state.capabilities?.authorization_version,
    route.fullPath,
  ],
  () => {
    clear()
    void load()
  },
  { immediate: true, flush: 'sync' },
)
const unregister = registerNavigationGuard(
  () =>
    !project.value ||
    (!busy.value &&
      ((!dirty.value && !pending.value) ||
        window.confirm('报告编辑或未确认的请求将离开当前页面，确定继续吗？'))),
)
onBeforeUnmount(() => {
  unregister()
  clear()
})
function goto(report?: string, version?: string, pub = published.value) {
  return router.push({
    name: version ? 'report-version' : report ? 'report-detail' : 'project-reports',
    params: {
      projectId: project.value,
      ...(report ? { reportId: report } : {}),
      ...(version ? { version } : {}),
    },
    query: pub ? { published: '1' } : {},
  })
}
async function listSources(more = false) {
  await run(async (signal) => {
    const page = await reviewWorkbenchApi.list(
      project.value,
      more ? reviewCursor.value : null,
      signal,
    )
    signal.throwIfAborted()
    choices.value = more ? [...choices.value, ...page.items] : page.items
    reviewCursor.value = page.next_cursor
  })
}
function begin() {
  const current = doc.value
  if (current) {
    const content = structuredClone(current.snapshot.content)
    Object.assign(form, content, { citations: content.citations.map(citationInput) })
  } else {
    Object.assign(form, empty())
  }
  citationQuery.value = citationFeedback.value = ''
  citationHits.value = []
  sourceId.value = current?.source_review_id ?? ''
  sourceVersion.value = current?.source_review_version ?? ''
  reason.value = ''
  dirty.value = false
  editor.value = true
  void listSources()
}
function selectSource(e: Event) {
  const v = choices.value.find((c) => c.review_id === (e.target as HTMLSelectElement).value)
  if (v) {
    sourceId.value = v.review_id
    sourceVersion.value = v.version
    dirty.value = true
  }
}
function removeCitation(index: number) {
  form.citations.splice(index, 1)
  dirty.value = true
}
function addCitation() {
  form.citations.push({ title: '', version: '', location: '', excerpt: '', limitations: '' })
  dirty.value = true
}
async function searchCitations() {
  const query = citationQuery.value.trim()
  if (!query) return
  citationHits.value = []
  citationFeedback.value = ''
  await run(async (signal) => {
    try {
      const result = await knowledgeApi.search(project.value, query, '', signal)
      if (!signal.aborted) {
        citationHits.value = result.items
        if (!result.items.length) citationFeedback.value = '没有可读的匹配片段。'
      }
    } catch (failure) {
      if (failure instanceof ApiFailure && failure.status === 403) {
        if (!signal.aborted) citationFeedback.value = '当前账号没有知识检索许可。'
      } else throw failure
    }
  })
}
function addFragment(hit: KnowledgeHit) {
  if (form.citations.length >= 30) return
  const id = hit.document.document_id,
    v = hit.document.version,
    n = hit.fragment.ordinal
  if (
    form.citations.some(
      (c) => 'document_id' in c && c.document_id === id && c.version === v && c.ordinal === n,
    )
  )
    return
  form.citations.push({ document_id: id, version: v, ordinal: n })
  dirty.value = true
}
function fragmentRoute(c: { document_id: string; version: string; ordinal: number }) {
  return {
    name: 'knowledge-citation',
    params: {
      projectId: project.value,
      documentId: c.document_id,
      version: c.version,
      ordinal: String(c.ordinal),
    },
  }
}
function cancelEdit() {
  editor.value = false
  dirty.value = false
}
async function persist(action: Change['action'] | 'generate') {
  if (!state.csrf || !project.value || !reason.value.trim()) {
    error.value = '请填写操作理由。'
    return
  }
  if (!pending.value) {
    const edits = ['generate', 'edit', 'revise'].includes(action)
    if (
      edits &&
      (!form.title.trim() ||
        !form.audience.trim() ||
        !form.scope.trim() ||
        !form.limitations.trim() ||
        !sourceId.value ||
        !sourceVersion.value)
    ) {
      error.value = '请填写标题、范围、受众、限制并选择复核来源。'
      return
    }
    if (
      edits &&
      form.citations.some((c) => !('document_id' in c) && Object.values(c).some((v) => !v.trim()))
    ) {
      error.value = '请补全每条引用的版本、定位、摘录与限制。'
      return
    }
    const fields = JSON.parse(JSON.stringify(form)) as ReportText
    const body: Generate | Change =
      action === 'generate'
        ? {
            review_id: sourceId.value,
            review_version: sourceVersion.value,
            content: fields,
            reason: reason.value.trim(),
          }
        : {
            action,
            expected_version: doc.value!.version,
            reason: reason.value.trim(),
            ...(edits
              ? { content: fields, review_id: sourceId.value, review_version: sourceVersion.value }
              : {}),
          }
    pending.value = { report: identity.value, body, key: crypto.randomUUID() }
  }
  const saved = pending.value,
    csrf = state.csrf
  let result: ReportDetails | null = null
  await run(async (signal) => {
    try {
      result = await reportApi.write(
        project.value,
        saved.report,
        saved.body,
        saved.key,
        csrf,
        signal,
      )
    } catch (e) {
      if (e instanceof ApiFailure && e.status > 0 && e.status < 500 && e.status !== 429)
        pending.value = null
      throw e
    }
    signal.throwIfAborted()
    pending.value = null
    dirty.value = false
    editor.value = false
    reason.value = ''
    doc.value = result
  })
  const row = result as ReportDetails | null
  if (row) {
    if (identity.value !== row.report_id || revision.value || published.value)
      await goto(row.report_id, undefined, false)
    else await load()
    notice.value = '已保存 ' + row.code + ' · v' + row.version
  }
}
const historical = computed(() => !!revision.value || published.value)
async function download(includeImages = false) {
  const current = doc.value
  if (!current) return
  await run(async (signal) => {
    const response = await fetch(
      reportApi.exportPath(project.value, current.report_id, current.version, published.value) +
        (includeImages ? '&include_images=true' : ''),
      { credentials: 'same-origin', cache: 'no-store', redirect: 'error', signal },
    )
    if (!response.ok) throw new ApiFailure(response.status)
    if (!response.headers.get('content-type')?.startsWith('text/html'))
      throw new ApiFailure(0, 'invalid-response')
    const blob = await response.blob()
    signal.throwIfAborted()
    const url = URL.createObjectURL(blob),
      a = document.createElement('a')
    a.href = url
    a.download = current.code + '-v' + current.version + '.html'
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    notice.value = '已导出该版本的可打印 HTML。'
  })
}
</script>
<template>
  <main class="reports" v-if="project && !state.revalidating">
    <header>
      <h1>巡检报告</h1>
      <button v-if="identity" :disabled="busy" @click="goto()">返回列表</button>
    </header>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="busy" role="status">正在核对报告…</p>
    <ReportBatches
      v-if="!identity && !editor"
      :key="project + state.capabilities?.authorization_version + state.account?.id"
      :project="project"
      :csrf="state.csrf"
    />
    <section v-if="!identity && !editor">
      <div class="actions">
        <button :disabled="busy" @click="goto(undefined, undefined, !published)">
          {{ published ? '查看编制工作区' : '查看已发布报告' }}
        </button>
        <button v-if="!published" :disabled="busy" @click="begin">从复核记录生成报告</button>
      </div>
      <p v-if="!entries.length && !busy">当前范围没有可读取的报告。</p>
      <ul>
        <li v-for="r in entries" :key="r.report_id">
          <button @click="goto(r.report_id)">
            {{ r.title }} · {{ reportStates[r.state] }} · v{{ r.version }}
          </button>
        </li>
      </ul>
      <button v-if="next" @click="load(true)">加载更多</button>
    </section>
    <section v-if="doc && !editor">
      <h2>{{ doc.title }}</h2>
      <p>
        {{ doc.code }} · 第 {{ doc.edition }} 版 · v{{ doc.version }} ·
        {{ reportStates[doc.state] }}
      </p>
      <p>{{ doc.snapshot.content.scope }} · {{ doc.snapshot.content.audience }}</p>
      <div class="prose">{{ doc.snapshot.content.body }}</div>
      <h3>适用限制</h3>
      <p>{{ doc.snapshot.content.limitations }}</p>
      <h3>复核与证据</h3>
      <RouterLink
        :to="{
          name: 'review-version',
          params: {
            projectId: project,
            reviewId: doc.source_review_id,
            version: doc.source_review_version,
          },
        }"
        >查看来源复核 v{{ doc.source_review_version }}</RouterLink
      >
      <p v-if="doc.snapshot.source.decision">
        {{ doc.snapshot.source.decision.opinion }} · {{ doc.snapshot.source.decision.reason }} ·
        {{ doc.snapshot.source.decision.id }}
      </p>
      <p v-else>本版尚无已签署的专业意见。</p>
      <article
        v-for="o in doc.snapshot.source.observations"
        :key="o.observation_id + o.observation_version"
      >
        <h4>观测 {{ o.observation_id }} · v{{ o.observation_version }}</h4>
        <p class="prose">{{ o.description }}</p>
        <p>{{ o.limitations }}</p>
        <details>
          <summary>点位与证据版本</summary>
          <p>点位 {{ o.point_id }} · v{{ o.point_version }}</p>
          <div v-for="e in [o.evidence, ...o.annotation_snapshots]" :key="e.snapshot_id">
            <p>快照 {{ e.snapshot_id }} · {{ e.manifest_sha256 }}</p>
            <ul>
              <li v-for="f in e.files" :key="f.file_id">
                {{ f.role }} · {{ f.file_id }} · {{ f.width }} × {{ f.height }} 像素 ·
                {{ f.sha256 }}
              </li>
            </ul>
            <ul>
              <li v-for="a in e.annotations" :key="a.id">
                {{ a.label }} · {{ a.annotation_id }} v{{ a.version }} ·
                {{ a.geometry.coordinates }} · {{ a.reason }}
              </li>
            </ul>
          </div>
        </details>
        <section v-for="m in o.measurements" :key="m.id" aria-label="人工两点测量">
          <h5>人工两点测量</h5>
          <p>
            工作图线段 {{ m.result.length_px }} px · 端点 {{ m.result.start.join('，') }} 至
            {{ m.result.end.join('，') }}
          </p>
          <p v-if="m.result.physical">
            同平面标尺估值 {{ m.result.physical.length_mm }} mm，误差界 ±{{
              m.result.physical.error_bound_mm
            }}
            mm · 距离 {{ m.result.physical.working_distance_m }} m · 标定
            {{ m.result.physical.calibration_id }} · {{ m.result.physical.calibration_sha256 }} ·
            误差依据 {{ m.result.physical.assessment_ref }}
          </p>
          <p v-else>
            仅像素量。{{ m.result.limitations.map((code) => measurementLimits[code]).join('、') }}。
          </p>
          <details>
            <summary>测量来源</summary>
            <p>
              原图 {{ m.result.original_file_id }} · 工作图 {{ m.result.working_file_id }} ·
              {{ m.result.working_sha256 }}
            </p>
            <p>
              记录 {{ m.id }} · 复核 v{{ m.review_version }} · 记录人 {{ m.author_account_id }} ·
              {{ m.created_at }}
            </p>
          </details>
        </section>
        <p v-for="r in o.risk.expert_opinions" :key="r.decision_id">
          人工风险意见：{{ r.assessment }} · {{ r.risk_opinion }} · {{ r.basis }} ·
          {{ r.change_description }}
        </p>
      </article>
      <h3>资料引用</h3>
      <p v-if="!doc.snapshot.content.citations.length">本版未引用知识资料。</p>
      <div v-for="(c, index) in doc.snapshot.content.citations" :key="index">
        <strong>{{ c.title }} · {{ c.version }}</strong>
        <p>{{ c.location }} · {{ c.excerpt }} · {{ c.limitations }}</p>
        <RouterLink v-if="'document_id' in c" :to="fragmentRoute(c)"
          >查看 {{ c.edition }} · 冻结来源片段 {{ c.ordinal }}</RouterLink
        >
      </div>
      <h3>版本记录</h3>
      <p>{{ doc.created_at }} · 经办账号 {{ doc.changed_by_account_id }} · {{ doc.reason }}</p>
      <p v-if="doc.reviewer_actor_id">复核主体 {{ doc.reviewer_actor_id }}</p>
      <p>{{ doc.content_digest }}</p>
      <p v-if="doc.predecessor_digest">前一发布版 {{ doc.predecessor_digest }}</p>
      <button @click="download()" :disabled="busy">导出报告与证据索引</button>
      <button @click="download(true)" :disabled="busy">连同授权照片导出</button>
      <div class="actions">
        <button v-for="h in history" :key="h.version" @click="goto(h.report_id, h.version)">
          v{{ h.version }} · {{ reportStates[h.state] }}</button
        ><button v-if="older" @click="load(true)">较早版本</button>
      </div>
      <button v-if="revision" @click="goto(doc.report_id, undefined, published)">
        返回当前版本
      </button>
      <fieldset v-if="!historical" :disabled="busy || !!pending">
        <legend>报告操作</legend>
        <label>操作理由<input v-model="reason" maxlength="2000" /></label>
        <button v-if="['draft', 'reviewed', 'published'].includes(doc.state)" @click="begin">
          {{ doc.state === 'published' ? '从发布版创建修订' : '编辑草稿' }}
        </button>
        <button v-if="doc.state === 'draft'" @click="persist('submit')">提交报告复核</button>
        <template v-if="doc.state === 'in_review'"
          ><button @click="persist('approve')">签署报告复核</button
          ><button @click="persist('return')">退回修改</button></template
        >
        <button v-if="doc.state === 'reviewed'" @click="persist('publish')">发布已复核版本</button>
      </fieldset>
    </section>
    <form
      v-if="editor"
      @submit.prevent="persist(!doc ? 'generate' : doc.state === 'published' ? 'revise' : 'edit')"
      @input="dirty = true"
    >
      <fieldset :disabled="busy || !!pending">
        <legend>{{ doc ? '修订报告' : '生成报告草稿' }}</legend>
        <label
          >复核来源<select :value="sourceId" @change="selectSource">
            <option value="">选择记录</option>
            <option v-for="s in choices" :key="s.review_id" :value="s.review_id">
              {{ s.review_id }} · v{{ s.version }} · {{ reviewStateNames[s.state] }}
            </option>
          </select></label
        >
        <button v-if="reviewCursor" type="button" @click="listSources(true)">更多复核记录</button>
        <label>标题<input v-model="form.title" required maxlength="200" /></label
        ><label>范围<input v-model="form.scope" required maxlength="2000" /></label>
        <label>受众<input v-model="form.audience" required maxlength="200" /></label
        ><label>正文<textarea v-model="form.body" rows="10" maxlength="50000" /></label>
        <label>适用限制<textarea v-model="form.limitations" required maxlength="2000" /></label>
        <fieldset>
          <legend>从已发布知识中选取片段</legend>
          <label
            >检索资料<input
              v-model="citationQuery"
              maxlength="200"
              @keydown.enter.prevent="searchCitations"
          /></label>
          <button type="button" :disabled="!citationQuery.trim() || busy" @click="searchCitations">
            查找片段
          </button>
          <p v-if="citationFeedback" role="status">{{ citationFeedback }}</p>
          <ul v-if="citationHits.length">
            <li
              v-for="hit in citationHits"
              :key="
                hit.document.document_id + ':' + hit.document.version + ':' + hit.fragment.ordinal
              "
            >
              {{ hit.document.title }} · {{ hit.document.edition }} · 第
              {{ hit.fragment.page_from }}–{{ hit.fragment.page_to }} 页
              <p>{{ hit.fragment.text }}</p>
              <button
                type="button"
                :disabled="form.citations.length >= 30"
                @click="addFragment(hit)"
              >
                引用片段 {{ hit.fragment.ordinal }}
              </button>
            </li>
          </ul>
        </fieldset>
        <fieldset v-for="(c, index) in form.citations" :key="index">
          <legend>资料引用 {{ index + 1 }}</legend>
          <p v-if="'document_id' in c">
            知识文档 {{ c.document_id }} · v{{ c.version }} · 片段 {{ c.ordinal }}
          </p>
          <template v-else
            ><label>资料名称<input v-model="c.title" required /></label
            ><label>版本<input v-model="c.version" required /></label>
            <label>页码或段落<input v-model="c.location" required /></label
            ><label>摘录<textarea v-model="c.excerpt" required /></label
            ><label>适用限制<input v-model="c.limitations" required /></label
          ></template>
          <button type="button" @click="removeCitation(index)">移除引用</button>
        </fieldset>
        <button type="button" :disabled="form.citations.length >= 30" @click="addCitation">
          添加人工资料引用
        </button>
        <label>编制或修订理由<input v-model="reason" required maxlength="2000" /></label
        ><button type="submit">保存报告版本</button>
        <button type="button" @click="cancelEdit">取消编辑</button>
      </fieldset>
    </form>
    <button v-if="pending" :disabled="busy" @click="persist('generate')">使用原请求重试</button>
    <button v-if="error && !pending" :disabled="busy" @click="load()">重新读取当前版本</button>
  </main>
</template>
<style scoped>
.reports {
  max-width: 64rem;
  display: grid;
  gap: 1rem;
  overflow-wrap: anywhere;
}
.reports header,
.actions {
  display: flex;
  align-items: center;
  gap: 0.7rem;
  flex-wrap: wrap;
}
.reports header {
  justify-content: space-between;
}
.reports section,
.reports article,
.reports fieldset {
  display: grid;
  gap: 0.65rem;
  min-width: 0;
}
.reports article {
  border-inline-start: 3px solid var(--ct-border);
  padding-inline: 1rem;
}
.reports p,
.reports h1,
.reports h2,
.reports h3,
.reports h4 {
  margin: 0.3rem 0;
}
.reports label {
  display: grid;
  gap: 0.35rem;
}
.reports input,
.reports textarea,
.reports select {
  max-width: 100%;
  padding: 0.5rem;
}
.reports button {
  justify-self: start;
  padding: 0.45rem 0.7rem;
}
.prose {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
[role='alert'] {
  color: var(--ct-danger, #963c36);
}
</style>
