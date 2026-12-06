<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { ApiFailure, createTransport, failureFeedback } from '../services/transport.ts'
import { record, id, text, invalid, choice } from '../services/inspection-boundary.ts'
import { timestamp, versionString } from '../services/api.ts'
const props = defineProps<{ project: string; csrf: string | null }>()
const request = createTransport(),
  controller = new AbortController()
const path = () => `/api/projects/${id(props.project)}/announcements`
const roles = ['PROJECT_MANAGER', 'INSPECTOR', 'EXPERT', 'KNOWLEDGE_MANAGER', 'VIEWER'] as const
const labels = {
  PROJECT_MANAGER: '项目经理',
  INSPECTOR: '巡检员',
  EXPERT: '专家',
  KNOWLEDGE_MANAGER: '知识管理员',
  VIEWER: '观察员',
}
const stateLabels = { draft: '草稿', published: '已发布', withdrawn: '已下线' }
const importanceLabels = { normal: '普通', important: '重要', urgent: '紧急' }
const importanceOptions = ['normal', 'important', 'urgent'] as const
function parse(raw: unknown) {
  const r = record(raw, [
    'title',
    'body',
    'audience',
    'expires_at',
    'document_id',
    'document_version',
    'id',
    'version',
    'state',
    'actor',
    'occurred_at',
    'importance',
  ])
  if (!Array.isArray(r.audience) || !r.audience.length || r.audience.length > 5) return invalid()
  return {
    id: id(r.id),
    version: versionString(r.version),
    title: text(r.title, 160),
    body: text(r.body, 12000),
    audience: r.audience.map((x) => choice(x, roles)),
    expires_at: r.expires_at === null ? null : timestamp(r.expires_at),
    document_id: r.document_id === null ? null : id(r.document_id),
    document_version: r.document_version === null ? null : versionString(r.document_version),
    state: choice(r.state, ['draft', 'published', 'withdrawn'] as const),
    actor: id(r.actor),
    occurred_at: timestamp(r.occurred_at),
    importance: choice(r.importance, importanceOptions),
  }
}
const items = shallowRef<ReturnType<typeof parse>[]>([]),
  open = ref(false),
  enabled = ref(false),
  canEdit = ref(false),
  busy = ref(false),
  error = ref(''),
  next = ref<string | null>(null)
const title = ref(''),
  body = ref(''),
  importance = ref<(typeof importanceOptions)[number]>('normal'),
  audience = ref<Array<(typeof roles)[number]>>([]),
  doc = ref(''),
  version = ref(''),
  expiry = ref(''),
  editing = shallowRef<ReturnType<typeof parse> | null>(null)
let last: { content: string; request_id: string } | null = null
const formatDate = (value: string) => new Date(value).toLocaleString('zh-CN')
async function fetchPage(cursor: string | null = null) {
  const q = new URLSearchParams({ include_importance: 'true' })
  if (cursor) q.set('after', cursor)
  const page = record(await request(path() + '?' + q, { signal: controller.signal }), [
    'can_edit',
    'show_announcements',
    'items',
    'next_cursor',
  ])
  if (
    typeof page.can_edit !== 'boolean' ||
    typeof page.show_announcements !== 'boolean' ||
    !Array.isArray(page.items)
  )
    return invalid()
  const rows = page.items.map(parse)
  canEdit.value = page.can_edit
  enabled.value = page.show_announcements
  items.value = cursor ? [...items.value, ...rows] : rows
  next.value = page.next_cursor === null ? null : id(page.next_cursor)
}
async function run(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await action()
  } catch (e) {
    if (!controller.signal.aborted) {
      error.value = failureFeedback(e).message
      if (e instanceof ApiFailure && [401, 403, 404].includes(e.status)) {
        items.value = []
        canEdit.value = false
        enabled.value = false
        edit(null)
        next.value = null
      }
    }
  } finally {
    busy.value = false
  }
}
function edit(row: ReturnType<typeof parse> | null) {
  editing.value = row
  title.value = row?.title ?? ''
  body.value = row?.body ?? ''
  importance.value = row?.importance ?? 'normal'
  audience.value = [...(row?.audience ?? roles)]
  doc.value = row?.document_id ?? ''
  version.value = row?.document_version ?? ''
  expiry.value = row?.expires_at ?? ''
}
async function post(suffix: string, data: unknown) {
  if (!props.csrf) return invalid()
  return request(path() + suffix, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': props.csrf },
    body: JSON.stringify(data),
    signal: controller.signal,
  })
}
function submitForm(event: SubmitEvent) {
  const publish =
    event.submitter instanceof HTMLButtonElement && event.submitter.value === 'publish'
  change(publish ? 'save_and_publish' : 'save', editing.value)
}
function change(
  action: 'save' | 'publish' | 'withdraw' | 'save_and_publish',
  row: ReturnType<typeof parse> | null,
) {
  void run(async () => {
    const fromForm = action === 'save' || action === 'save_and_publish'
    const command = {
      id: row?.id ?? null,
      expected_version: row?.version ?? null,
      action,
      title: fromForm ? title.value.trim() : row!.title,
      body: fromForm ? body.value.trim() : row!.body,
      audience: fromForm ? audience.value : row!.audience,
      document_id: fromForm ? doc.value.trim() || null : row!.document_id,
      document_version: fromForm ? version.value.trim() || null : row!.document_version,
      expires_at: fromForm ? expiry.value.trim() || null : row!.expires_at,
      ...(fromForm ? { importance: importance.value } : {}),
    }
    const content = JSON.stringify(command)
    if (last?.content !== content) last = { content, request_id: crypto.randomUUID() }
    parse(await post('?include_importance=true', { ...command, request_id: last.request_id }))
    last = null
    edit(null)
    await fetchPage()
  })
}
onMounted(() => {
  edit(null)
  void run(() => fetchPage())
})
onBeforeUnmount(() => controller.abort())
</script>
<template>
  <section aria-label="项目公告">
    <button :aria-expanded="open" @click="open = !open">项目公告</button>
    <p v-if="enabled && !open && items.some((a) => a.state === 'published')">
      当前项目有已发布公告。
    </p>
    <template v-if="open">
      <button :disabled="busy" @click="run(() => fetchPage())">刷新公告</button>
      <button
        :disabled="busy"
        @click="
          run(async () => {
            await post('/preferences', { show_announcements: !enabled })
            await fetchPage()
          })
        "
      >
        {{ enabled ? '关闭首页公告提醒' : '开启首页公告提醒' }}
      </button>
      <p>巡检、复核和补证待办继续送达。</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <article v-for="a in items" :key="a.id">
        <h3>
          {{ a.title }}
          <small v-if="a.importance !== 'normal'">（{{ importanceLabels[a.importance] }}）</small>
        </h3>
        <p style="white-space: pre-wrap">{{ a.body }}</p>
        <p>{{ stateLabels[a.state] }} · v{{ a.version }} · {{ formatDate(a.occurred_at) }}</p>
        <RouterLink
          v-if="a.document_id && a.document_version"
          :to="{
            name: 'knowledge-citation',
            params: {
              projectId: project,
              documentId: a.document_id,
              version: a.document_version,
              ordinal: '1',
            },
          }"
          >关联文档 v{{ a.document_version }}</RouterLink
        >
        <template v-if="canEdit"
          ><button v-if="a.state !== 'published'" @click="edit(a)">编辑</button>
          <button v-if="a.state === 'draft'" :disabled="busy" @click="change('publish', a)">
            发布
          </button>
          <button v-if="a.state === 'published'" :disabled="busy" @click="change('withdraw', a)">
            下线
          </button></template
        >
      </article>
      <p v-if="!busy && !error && !items.length">暂无可见公告。</p>
      <button v-if="next" :disabled="busy" @click="run(() => fetchPage(next))">更多公告</button>
      <form v-if="canEdit" @submit.prevent="submitForm">
        <fieldset :disabled="busy">
          <legend>{{ editing ? '修订公告' : '新建公告' }}</legend>
          <label>标题<input v-model="title" required maxlength="160" /></label
          ><label>正文<textarea v-model="body" required maxlength="12000" /></label>
          <label
            >重要级别<select v-model="importance">
              <option v-for="code in importanceOptions" :key="code" :value="code">
                {{ importanceLabels[code] }}
              </option>
            </select></label
          >
          <label v-for="r in roles" :key="r"
            ><input type="checkbox" v-model="audience" :value="r" />{{ labels[r] }}</label
          >
          <label>失效时间（含时区，可留空）<input v-model="expiry" /></label>
          <label>关联知识文档编号（可留空）<input v-model="doc" /></label
          ><label>文档版本<input v-model="version" /></label>
          <button type="submit" :disabled="!audience.length">保存草稿</button>
          <button type="submit" value="publish" :disabled="!audience.length">保存并发布</button
          ><button type="button" @click="edit(null)">清空编辑区</button>
        </fieldset>
      </form>
    </template>
  </section>
</template>
<style scoped>
fieldset {
  display: grid;
  gap: 0.6rem;
}
article {
  border-block-end: 1px solid var(--ct-border);
  padding-block: 1rem;
}
button {
  margin: 0.2rem;
  padding: 0.45rem 0.7rem;
}
label {
  display: block;
}
textarea {
  min-height: 5rem;
  width: 100%;
}
</style>
