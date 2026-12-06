<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { workspace } from '../state/workspace.ts'
import {
  knowledgeApi,
  type KnowledgeSummary,
  type KnowledgeEdition,
  type KnowledgeAction,
  type Citation,
} from '../services/knowledge.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
import { createCommandRetry } from '../domain/inspection-workbench.ts'
import { registerNavigationGuard } from '../domain/navigation-guard.ts'
import KnowledgeEditor from '../components/knowledge/KnowledgeEditor.vue'
const route = useRoute(),
  router = useRouter(),
  ws = workspace.state
const scope = computed(() =>
  ws.sessionState === 'authenticated' &&
  ws.context === 'ready' &&
  ws.capabilities?.navigation_keys.includes('knowledge') &&
  ws.capabilities.project.id === route.params.projectId
    ? [
        ws.account?.id,
        ws.account?.actor_subject_id,
        ws.capabilities.project.id,
        ws.capabilities.authorization_version,
      ].join(':')
    : '',
)
const p = computed(() => String(route.params.projectId)),
  d = computed(() => String(route.params.documentId ?? '')),
  v = computed(() => String(route.params.version ?? '')),
  ordinal = computed(() => Number(route.params.ordinal ?? 0))
const list = shallowRef<KnowledgeSummary[]>([]),
  doc = shallowRef<KnowledgeEdition | null>(null),
  prior = shallowRef<KnowledgeEdition | null>(null),
  citation = shallowRef<Citation | null>(null)
const hits = shallowRef<Citation[]>([]),
  query = ref(''),
  material = ref(''),
  searched = ref(false),
  basis = ref(''),
  canImport = ref(false),
  cursor = ref<string | null>(null),
  editing = ref(false),
  comparison = ref(''),
  busy = ref(false),
  notice = ref('')
const assistance = shallowRef<Awaited<ReturnType<typeof knowledgeApi.assistance>> | null>(null)
let assistanceKey = ''
let queryRevision = 0
const uncertain = ref<KnowledgeAction | null>(null),
  editor = ref<InstanceType<typeof KnowledgeEditor> | null>(null),
  retry = createCommandRetry()
const labels: Record<KnowledgeSummary['state'], string> = {
  draft: '草稿',
  quarantined: '待核验（隔离）',
  in_review: '待审核',
  reviewed: '已审核待发布',
  effective: '已发布',
  superseded: '已被新版替代',
  withdrawn: '已撤回',
}
const actions: Record<KnowledgeAction, string> = {
  submit: '提交审核',
  review: '确认核验依据',
  publish: '发布此版本',
  withdraw: '撤回此版本',
}
let owner = new AbortController()
const dirty = computed(() => !!(editor.value?.dirty || basis.value.trim() || uncertain.value))
const guard = registerNavigationGuard(
  () =>
    !busy.value &&
    !editor.value?.busy &&
    (!dirty.value || window.confirm('尚有未保存的知识编制内容。确定离开吗？')),
  () => dirty.value || busy.value || !!editor.value?.busy,
)
function clean() {
  owner.abort()
  owner = new AbortController()
  list.value = []
  doc.value = prior.value = null
  citation.value = null
  assistance.value = null
  assistanceKey = ''
  hits.value = []
  searched.value = false
  query.value = material.value = basis.value = comparison.value = notice.value = ''
  cursor.value = null
  canImport.value = editing.value = false
  uncertain.value = null
  retry.clear()
  busy.value = false
}
function denied(e: unknown) {
  if (e instanceof ApiFailure && [401, 403, 404].includes(e.status)) {
    clean()
    if (e.status === 401) workspace.invalidateSession()
    notice.value = failureFeedback(e).message
  }
}
async function run(fn: (signal: AbortSignal) => Promise<void>) {
  if (!scope.value || busy.value || ws.revalidating) return
  const active = owner
  busy.value = true
  notice.value = ''
  try {
    await fn(active.signal)
  } catch (e) {
    if (!active.signal.aborted) {
      denied(e)
      notice.value = failureFeedback(e).message
    }
  } finally {
    if (!active.signal.aborted) busy.value = false
  }
}
async function load() {
  await run(async (s) => {
    if (d.value && ordinal.value) {
      const result = await knowledgeApi.citation(p.value, d.value, v.value, ordinal.value, s)
      if (!s.aborted) citation.value = result
    } else if (d.value) {
      const result = await knowledgeApi.edition(p.value, d.value, v.value, s)
      if (!s.aborted) doc.value = result
    } else {
      const page = await knowledgeApi.list(p.value, cursor.value, s)
      if (!s.aborted) {
        list.value = [...list.value, ...page.items]
        cursor.value = page.next_cursor
        canImport.value = page.can_import
      }
    }
  })
}
watch(
  () => [scope.value, d.value, v.value, ordinal.value],
  () => {
    clean()
    if (scope.value) void load()
  },
  { immediate: true, flush: 'sync' },
)
onBeforeUnmount(() => {
  guard()
  clean()
})
function location(documentId: string, version: string, n?: number) {
  return {
    name: n ? 'knowledge-citation' : 'knowledge-version',
    params: { projectId: p.value, documentId, version, ...(n ? { ordinal: String(n) } : {}) },
  }
}
async function search() {
  const text = query.value.trim()
  const filter = material.value.trim()
  if (!text) return
  await run(async (s) => {
    hits.value = []
    assistance.value = null
    searched.value = false
    const result = await knowledgeApi.search(p.value, text, filter, s)
    if (!s.aborted && query.value.trim() === text && material.value.trim() === filter) {
      hits.value = result.items
      searched.value = true
    }
  })
}
async function assist() {
  const question = query.value.trim()
  if (!question) return
  const revision = queryRevision
  await run(async (signal) => {
    hits.value = []
    searched.value = false
    assistance.value = null
    assistanceKey ||= crypto.randomUUID()
    const result = await knowledgeApi.assistance(
      p.value,
      question,
      material.value.trim(),
      ws.csrf,
      assistanceKey,
      signal,
    )
    if (signal.aborted || revision !== queryRevision) return
    assistanceKey = ''
    assistance.value = result
    hits.value = result.references
  })
}
watch(
  [query, material],
  () => {
    hits.value = []
    queryRevision++
    assistance.value = null
    assistanceKey = ''
    searched.value = false
  },
  { flush: 'sync' },
)
async function compare() {
  prior.value = null
  if (comparison.value)
    await run(async (s) => {
      const result = await knowledgeApi.edition(p.value, d.value, comparison.value, s)
      if (!s.aborted) prior.value = result
    })
}
async function change(action: KnowledgeAction) {
  const selected = doc.value
  if (!selected || !basis.value.trim() || !selected.allowed_actions.includes(action)) return
  await run(async (s) => {
    try {
      await knowledgeApi.change(
        p.value,
        selected,
        action,
        basis.value.trim(),
        ws.csrf,
        retry.key(action, selected.document_id, [selected.revision, basis.value.trim()]),
        s,
      )
    } catch (e) {
      if (e instanceof ApiFailure && e.status && e.status < 500) {
        retry.clear()
        uncertain.value = null
      } else uncertain.value = action
      throw e
    }
    if (s.aborted) return
    retry.clear()
    uncertain.value = null
    basis.value = ''
    const result = await knowledgeApi.edition(p.value, d.value, v.value, s)
    if (!s.aborted) doc.value = result
  })
}
async function saved(id: string, version: string) {
  editing.value = false
  basis.value = ''
  await router.push(location(id, version))
}
function cancel() {
  if (!editor.value?.dirty || window.confirm('确定舍弃这次编辑吗？')) editing.value = false
}
const date = (t: string) => new Date(t).toLocaleString('zh-CN')
</script>
<template>
  <section class="knowledge">
    <h1>知识资料</h1>
    <p v-if="notice" role="alert">
      {{ notice }} <button v-if="!busy && scope" @click="load">重新读取</button>
    </p>
    <p v-if="!scope">当前项目无法访问此页面。</p>
    <p v-if="busy" role="status">正在处理…</p>
    <template v-if="scope">
      <RouterLink v-if="d" :to="{ name: 'project-knowledge', params: { projectId: p } }"
        >返回知识资料</RouterLink
      >
      <KnowledgeEditor
        v-if="editing"
        ref="editor"
        :project="p"
        :csrf="ws.csrf"
        :previous="doc ?? undefined"
        @saved="saved"
        @cancel="cancel"
        @failure="denied"
      />
      <template v-else-if="!d"
        ><form @submit.prevent="search">
          <label>检索有效知识<input v-model="query" type="search" maxlength="200" required /></label
          ><label
            >材质范围<input v-model="material" maxlength="200" placeholder="可选，如红砖" /></label
          ><button :disabled="busy">检索</button>
          <button type="button" :disabled="busy || !query.trim()" @click="assist">
            生成复核参考
          </button>
        </form>
        <section v-if="assistance" aria-label="复核参考">
          <h2>
            {{ assistance.disposition === 'expert_review' ? '需要专家核对' : '可供核对的来源' }}
          </h2>
          <ul>
            <li v-for="line in assistance.evidence_requests" :key="line">{{ line }}</li>
          </ul>
          <p v-for="(hint, i) in assistance.hints" :key="i">
            自动提示 ·
            {{ { assertion: '陈述', reported: '引述', negated: '否定' }[hint.context] }}「{{
              hint.matched
            }}」{{ hint.message }}
          </p>
        </section>
        <ol v-if="hits.length">
          <li v-for="h in hits" :key="h.document.document_id + h.fragment.ordinal">
            <RouterLink
              :to="location(h.document.document_id, h.document.version, h.fragment.ordinal)"
              >{{ h.document.title }} · {{ h.document.edition }} · 第 {{ h.fragment.page_from }}–{{
                h.fragment.page_to
              }}
              页，第 {{ h.fragment.paragraph }} 段</RouterLink
            >
            <p>{{ h.fragment.text }}</p>
          </li>
        </ol>
        <p v-else-if="searched">当前授权和材质范围内没有词法命中。</p>
        <section v-if="list.length || canImport">
          <h2>知识编制与审核</h2>
          <button v-if="canImport" @click="editing = true">导入新原文</button>
          <ul>
            <li v-for="a in list" :key="a.document_id">
              <RouterLink :to="location(a.document_id, a.version)"
                >{{ a.title }} · {{ a.edition }}</RouterLink
              >
              · {{ labels[a.state] }}
            </li>
          </ul>
          <button v-if="cursor" :disabled="busy" @click="load">继续载入文档</button>
        </section>
      </template>
      <article v-else-if="citation">
        <h2>{{ citation.document.title }} · {{ citation.document.edition }}</h2>
        <p>
          该精确版本当前状态：{{ labels[citation.document.state] }}。来源
          {{ citation.document.source_reference }}。
        </p>
        <p>
          页 {{ citation.fragment.page_from }}–{{ citation.fragment.page_to }} · 段
          {{ citation.fragment.paragraph }} · 片段 {{ citation.fragment.ordinal }}
        </p>
        <pre>{{ citation.fragment.text }}</pre>
        <p>{{ citation.document.applicability }} · {{ citation.document.materials.join('、') }}</p>
      </article>
      <article v-else-if="doc">
        <h2>{{ doc.title }}</h2>
        <p>{{ doc.edition }} · v{{ doc.version }} · {{ labels[doc.state] }}</p>
        <dl>
          <dt>来源</dt>
          <dd>{{ doc.source_reference }}</dd>
          <dt>用途依据</dt>
          <dd>{{ doc.rights_reference }}</dd>
          <dt>材质与适用范围</dt>
          <dd>{{ doc.materials.join('、') }} · {{ doc.applicability }}</dd>
          <dt>有效期间</dt>
          <dd>
            {{ date(doc.valid_from) }} 至
            {{ doc.valid_until ? date(doc.valid_until) : '未指定结束时间' }}
          </dd>
          <dt>本次依据</dt>
          <dd>{{ doc.basis }}</dd>
        </dl>
        <details>
          <summary>原文与定位</summary>
          <pre>{{ doc.original_text }}</pre>
          <ol>
            <li v-for="f in doc.fragments" :key="f.ordinal">
              第 {{ f.page_from }}–{{ f.page_to }} 页，第 {{ f.paragraph }} 段 · 字符
              {{ f.start_offset }}–{{ f.end_offset }}
              <pre>{{ f.text }}</pre>
            </li>
          </ol>
        </details>
        <template v-if="doc.versions.length > 1"
          ><label
            >对照版本<select v-model="comparison" :disabled="busy" @change="compare">
              <option value="">请选择</option>
              <option
                v-for="a in doc.versions.filter((x) => x !== doc!.version)"
                :value="a"
                :key="a"
              >
                v{{ a }}
              </option>
            </select></label
          >
          <div v-if="prior" class="pair">
            <div>
              <h3>{{ prior.edition }} · v{{ prior.version }}</h3>
              <pre>{{ prior.original_text }}</pre>
            </div>
            <div>
              <h3>{{ doc.edition }} · v{{ doc.version }}</h3>
              <pre>{{ doc.original_text }}</pre>
            </div>
          </div></template
        >
        <button v-if="doc.allowed_actions.includes('revise')" @click="editing = true">
          编制新版本
        </button>
        <template v-if="doc.allowed_actions.some((a) => a !== 'revise')"
          ><label
            >审核、发布或撤回依据<textarea
              v-model="basis"
              :disabled="!!uncertain || busy"
              required
              maxlength="2000"
            />
          </label>
          <button
            v-for="a in doc.allowed_actions.filter((k): k is KnowledgeAction => k !== 'revise')"
            :key="a"
            :disabled="busy || !basis.trim() || (!!uncertain && uncertain !== a)"
            @click="change(a)"
          >
            {{ actions[a] }}
          </button></template
        >
      </article></template
    >
  </section>
</template>
<style scoped>
.knowledge {
  display: grid;
  gap: 16px;
  max-width: 1050px;
  overflow-wrap: anywhere;
}
.knowledge h1,
.knowledge h2,
.knowledge p {
  margin: 0;
}
.knowledge article,
.knowledge form,
.knowledge section {
  display: grid;
  gap: 12px;
}
.knowledge label {
  display: grid;
  gap: 5px;
}
.knowledge button {
  width: fit-content;
}
.knowledge pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: var(--ct-surface);
  padding: 12px;
}
.knowledge dt {
  font-weight: 600;
}
.knowledge dd {
  margin: 2px 0 10px;
}
.pair {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(240px, 100%), 1fr));
  gap: 14px;
}
</style>
