<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { createLatestResource } from '../domain/async-resource.ts'
import { readFollowupStatistics, states } from '../services/followup-statistics.ts'
import { failureFeedback } from '../services/transport.ts'

const props = defineProps<{ project: string; start: string; end: string }>()
const stats = createLatestResource<Awaited<ReturnType<typeof readFollowupStatistics>>>()
const filter = ref<'all' | 'closed' | 'overdue' | 'paired'>('all')
const rows = computed(
  () => stats.state.data?.rows.filter((r) => filter.value === 'all' || r[filter.value]) ?? [],
)
const date = (at: string) =>
  new Date(at).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const load = () =>
  stats.load((s) => readFollowupStatistics(props.project, props.start, props.end, s))
onMounted(load)
onBeforeUnmount(() => stats.dispose())
</script>
<template>
  <section aria-label="复查统计">
    <h4>复查与复拍</h4>
    <p v-if="stats.state.pending" role="status">正在读取复查统计…</p>
    <p v-else-if="stats.state.error" role="alert">
      {{ failureFeedback(stats.state.error).message }} <button @click="load">重试</button>
    </p>
    <template v-else-if="stats.state.data">
      <p>按首次约定的截止日期纳入窗口。统计截至 {{ date(stats.state.data.asOf) }}。</p>
      <div class="counts">
        <button @click="filter = 'all'">全部复查 {{ stats.state.data.rows.length }}</button>
        <button @click="filter = 'closed'">已关闭且无可见重开 {{ stats.state.data.closed }}</button>
        <button @click="filter = 'overdue'">当前逾期 {{ stats.state.data.overdue }}</button>
        <button @click="filter = 'paired'">已绑定两期证据 {{ stats.state.data.paired }}</button>
      </div>
      <p v-if="!rows.length">该筛选下没有可读复查任务。</p>
      <ul v-else>
        <li v-for="r in rows" :key="r.task">
          <RouterLink
            :to="{
              name: 'followup-version',
              params: { projectId: project, followupId: r.task, version: r.version },
            }"
          >
            {{ r.point }} · {{ r.purpose === 'recapture' ? '复拍' : '复测' }} v{{ r.version }}
          </RouterLink>
          · {{ states[r.state] }} · 原截止 {{ date(r.original) }}
          <template v-if="r.current !== r.original"> · 当前截止 {{ date(r.current) }}</template>
          <template v-if="r.reopened"> · 重开轮次</template
          ><template v-if="r.successor"> · 已有后续轮次</template> ·
          {{ r.baseline ? '有基线' : '缺基线' }} · {{ r.feedback ? '有反馈证据' : '缺反馈证据' }}
        </li>
      </ul>
    </template>
  </section>
</template>
<style scoped>
.counts {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}
</style>
