<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { workspace } from '../state/workspace.ts'
import { readCases, type Case } from '../services/project-business.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
const route = useRoute(),
  ws = workspace.state
const project = computed(() =>
  ws.context === 'ready' &&
  ws.capabilities?.project.id === route.params.projectId &&
  ws.capabilities.navigation_keys.includes('knowledge')
    ? ws.capabilities.project.id
    : '',
)
const material = ref(''),
  component = ref(''),
  environment = ref(''),
  items = shallowRef<Case[]>([]),
  busy = ref(false),
  done = ref(false),
  notice = ref('')
let controller: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined
function clear() {
  controller?.abort()
  clearTimeout(timer)
  items.value = []
  done.value = false
  busy.value = false
  notice.value = ''
}
watch(
  [
    project,
    () => ws.capabilities?.authorization_version,
    () => ws.account?.id,
    material,
    component,
    environment,
  ],
  clear,
  { flush: 'sync' },
)
onBeforeUnmount(clear)
async function lookup() {
  clear()
  if (!project.value || !material.value.trim() || ws.revalidating) return
  const request = new AbortController()
  controller = request
  busy.value = true
  try {
    const result = await readCases(
      project.value,
      material.value.trim(),
      component.value.trim(),
      environment.value.trim(),
      request.signal,
    )
    if (request.signal.aborted) return
    const ttl = result.items.map(
      (row) => Date.parse(row.valid_until) - Date.parse(result.evaluated_at),
    )
    items.value = result.items
    done.value = true
    if (ttl.length) timer = setTimeout(clear, Math.min(Math.max(0, Math.min(...ttl)), 2147483647))
  } catch (e) {
    if (!request.signal.aborted) {
      notice.value = failureFeedback(e).message
      if (e instanceof ApiFailure && e.status === 401) workspace.invalidateSession()
    }
  } finally {
    if (!request.signal.aborted) busy.value = false
  }
}
</script>
<template>
  <main v-if="project">
    <h1>相似案例与样本</h1>
    <form @submit.prevent="lookup">
      <label
        >材质<input v-model="material" required maxlength="160" placeholder="如花岗岩"
      /></label>
      <label>部位<input v-model="component" maxlength="160" /></label
      ><label>环境<input v-model="environment" maxlength="160" /></label>
      <button :disabled="busy || !material.trim()">查找已复核案例</button>
    </form>
    <p role="status">
      {{
        notice ||
        (busy
          ? '正在读取案例…'
          : done && !items.length
            ? '当前材质及授权范围内没有有效的已确认案例。'
            : '')
      }}
    </p>
    <article v-for="c in items" :key="c.followup_id">
      <h2>
        <RouterLink
          :to="{
            name: 'condition-version',
            params: {
              projectId: project,
              conditionId: c.condition_id,
              version: c.condition_version,
            },
          }"
          >{{ c.title }}</RouterLink
        >
      </h2>
      <p>{{ c.material }} · {{ c.component }} · {{ c.environment }}</p>
      <p>
        相符条件：{{ c.matches.join('、') }}。{{
          c.differences.length ? '有差异的条件：' + c.differences.join('、') + '。' : ''
        }}成因须按本次证据复核。
      </p>
      <p>
        {{ c.review_state === 'confirmed' ? '专家已确认' : '专家已纠正' }} ·
        {{ c.followup_state === 'closed' ? '复查已关闭' : '复查已核验' }}。{{ c.outcome }}
      </p>
      <RouterLink
        :to="{
          name: 'review-version',
          params: { projectId: project, reviewId: c.review_id, version: c.review_version },
        }"
        >核对决定与证据</RouterLink
      >
      <RouterLink
        :to="{
          name: 'followup-version',
          params: { projectId: project, followupId: c.followup_id, version: c.followup_version },
        }"
        >查看跟踪结果</RouterLink
      >
      <details>
        <summary>样本与使用依据</summary>
        <p>{{ c.rights_reference }}</p>
        <p>快照 {{ c.sample_snapshot_id }}</p>
        <code v-for="h in c.sample_hashes" :key="h">{{ h }} </code>
      </details>
    </article>
  </main>
</template>
