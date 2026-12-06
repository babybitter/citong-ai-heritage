<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { readWork, readNotices, acknowledge, buckets } from '../services/personal.ts'
import type { WorkBucket } from '../services/personal.ts'
import { createLatestResource } from '../domain/async-resource.ts'
import { failureFeedback } from '../services/transport.ts'
import ProjectAnnouncements from './ProjectAnnouncements.vue'
import InspectionStatistics from './InspectionStatistics.vue'
const props = defineProps<{ project: string; csrf: string | null }>()
const work = createLatestResource<Awaited<ReturnType<typeof readWork>>>()
const notices = createLatestResource<Awaited<ReturnType<typeof readNotices>>>()
const active = ref<WorkBucket>('inspection'),
  unread = ref(false),
  showNotices = ref(false)
const names = {
  inspection: '我的巡检',
  expert_review: '待我复核',
  followup: '复查任务',
  overdue: '已逾期',
}
const events = {
  assigned: '收到分派',
  supplement: '要求补证',
  decision: '已签认',
  overdue: '已逾期',
}
const states: Record<string, string> = {
  draft: '待采集',
  needs_supplement: '待补证',
  assigned: '待受理',
  in_review: '复核中',
  unclaimed: '待认领',
  in_progress: '进行中',
  feedback_submitted: '已反馈',
  awaiting_acceptance: '待验收',
  professionally_checked: '已核验',
}
const write = new AbortController(),
  reading = ref(''),
  writeError = ref('')
function view(bucket: WorkBucket, after: string | null = null) {
  active.value = bucket
  work.cancel(true)
  return work.load((signal) => readWork(props.project, bucket, after, signal))
}
function inbox(after: string | null = null) {
  notices.cancel(true)
  return notices.load((signal) => readNotices(props.project, unread.value, after, signal))
}
function toggle() {
  showNotices.value = !showNotices.value
  if (showNotices.value) void inbox()
  else notices.cancel(true)
}
async function mark(id: string) {
  if (reading.value || !props.csrf) return
  reading.value = id
  writeError.value = ''
  try {
    await acknowledge(props.project, id, props.csrf, write.signal)
    if (!write.signal.aborted) await inbox()
  } catch (err) {
    if (!write.signal.aborted) writeError.value = failureFeedback(err).message
  } finally {
    reading.value = ''
  }
}
function target(kind: string, id: string) {
  if (kind === 'inspection')
    return { name: 'inspection-detail', params: { projectId: props.project, inspectionId: id } }
  if (kind === 'expert_review')
    return { name: 'review-detail', params: { projectId: props.project, reviewId: id } }
  return { path: `/projects/${props.project}/followups/${id}` }
}
const time = (v: string) => new Date(v).toLocaleString('zh-CN', { hour12: false })
onMounted(() => view('inspection'))
onBeforeUnmount(() => {
  work.dispose()
  notices.dispose()
  write.abort()
})
</script>
<template>
  <section class="personal-work" aria-labelledby="personal-heading">
    <h2 id="personal-heading">我的待办</h2>
    <p v-if="work.state.pending" role="status">正在读取待办…</p>
    <p v-else-if="work.state.error" role="alert">
      {{ failureFeedback(work.state.error).message }} <button @click="view(active)">重试</button>
    </p>
    <template v-if="work.state.data">
      <p v-if="work.state.data.excluded">此项目为演示资料，已从业务指标中排除。</p>
      <div class="work-metrics">
        <button v-for="b in buckets" :key="b" :aria-pressed="active === b" @click="view(b)">
          {{ names[b] }} <strong>{{ work.state.data.totals[b] }}</strong>
        </button>
      </div>
      <p>统计时间 {{ time(work.state.data.at) }}</p>
      <ul v-if="work.state.data.items.length">
        <li v-for="row in work.state.data.items" :key="row.kind + row.id">
          <RouterLink :to="target(row.kind, row.id)">{{ row.title }}</RouterLink> ·
          {{ states[row.state] || row.state }}
          <span v-if="row.due"> · 截止 {{ time(row.due) }}</span>
        </li>
      </ul>
      <p v-else>当前没有此类待办。</p>
      <button v-if="work.state.data.next" @click="view(active, work.state.data.next)">
        下一页
      </button>
    </template>
    <ProjectAnnouncements :project="project" :csrf="csrf" />
    <InspectionStatistics :project="project" />
    <button :aria-expanded="showNotices" @click="toggle">站内通知</button>
    <section v-if="showNotices" aria-label="站内通知">
      <label><input v-model="unread" type="checkbox" @change="inbox()" /> 只看未读</label>
      <p v-if="notices.state.pending" role="status">正在读取通知…</p>
      <p v-if="notices.state.error" role="alert">
        {{ failureFeedback(notices.state.error).message }} <button @click="inbox()">重试</button>
      </p>
      <p v-if="writeError" role="alert">{{ writeError }}</p>
      <template v-if="notices.state.data"
        ><p v-if="!notices.state.data.items.length">没有符合条件的通知。</p>
        <ul>
          <li v-for="n in notices.state.data.items" :key="n.id">
            <RouterLink :to="target(n.kind, n.target)"
              >{{ names[n.kind] }} · {{ events[n.event] }}</RouterLink
            >
            · {{ time(n.at) }}
            <button v-if="!n.read" :disabled="!!reading" @click="mark(n.id)">标记已读</button
            ><span v-else>已读</span>
          </li>
        </ul>
        <button v-if="notices.state.data.next" @click="inbox(notices.state.data.next)">
          下一页
        </button>
      </template>
    </section>
  </section>
</template>
<style scoped>
.personal-work {
  display: grid;
  gap: 0.75rem;
  margin-block: 1.5rem;
}
.personal-work button {
  justify-self: start;
  padding: 0.5rem 0.8rem;
}
.work-metrics {
  display: flex;
  gap: 0.5rem;
  flex-wrap: wrap;
}
.work-metrics button[aria-pressed='true'] {
  border-color: var(--ct-primary);
  font-weight: bold;
}
.personal-work li {
  margin-block: 0.6rem;
}
</style>
