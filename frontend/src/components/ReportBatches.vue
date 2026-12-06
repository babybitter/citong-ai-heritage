<script setup lang="ts">
import { reasons, reviewStates } from '../services/inspection-statistics.ts'
import { computed, onBeforeUnmount, ref, shallowRef } from 'vue'
import { batchApi, type BatchResult, type BatchSummary } from '../services/report-batches.ts'
import { reviewWorkbenchApi, reviewStateNames } from '../services/review-workbench.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
const props = defineProps<{ project: string; csrf: string | null }>()
const open = ref(false),
  busy = ref(false),
  error = ref(''),
  kind = ref<'daily' | 'periodic'>('periodic'),
  start = ref(''),
  end = ref('')
const windowEnd = computed(() => {
  if (kind.value === 'periodic') return end.value
  const day = new Date(start.value + 'T00:00:00Z')
  if (!Number.isFinite(day.getTime())) return ''
  day.setUTCDate(day.getUTCDate() + 1)
  return day.getUTCFullYear() <= 9999 ? day.toISOString().slice(0, 10) : ''
})
const batches = shallowRef<BatchSummary[]>([]),
  result = shallowRef<BatchResult | null>(null),
  next = ref<string | null>(null)
const sources = shallowRef<Awaited<ReturnType<typeof reviewWorkbenchApi.list>>['items']>([]),
  after = ref<string | null>(null),
  selected = ref<string[]>([])
const abort = new AbortController()
let pending: { body: object; key: string } | null = null
const uncertain = ref(false)
async function run(job: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    await job()
  } catch (e) {
    if (!abort.signal.aborted) {
      error.value = failureFeedback(e).message
      if (e instanceof ApiFailure && [401, 403, 404].includes(e.status)) {
        sources.value = []
        batches.value = []
        result.value = null
        selected.value = []
        pending = null
        uncertain.value = false
      }
    }
  } finally {
    busy.value = false
  }
}
async function reload(more = false) {
  const page = await batchApi.list(props.project, more ? next.value : null, abort.signal)
  batches.value = more ? [...batches.value, ...page.items] : page.items
  next.value = page.next
}
async function loadSource(more = false) {
  const page = await reviewWorkbenchApi.list(props.project, more ? after.value : null, abort.signal)
  sources.value = more ? [...sources.value, ...page.items] : page.items
  after.value = page.next_cursor
}
function toggle() {
  open.value = !open.value
  if (open.value)
    void run(async () => {
      await reload()
      await loadSource()
    })
}
function create() {
  if (!props.csrf) return
  void run(async () => {
    if (!pending) {
      const reviews = sources.value
        .filter((s) => selected.value.includes(s.review_id))
        .map((s) => ({ review_id: s.review_id, review_version: s.version }))
      if (
        !reviews.length ||
        reviews.length > 30 ||
        !start.value ||
        !windowEnd.value ||
        start.value >= windowEnd.value ||
        Date.parse(windowEnd.value) - Date.parse(start.value) > 31 * 86400000
      ) {
        error.value = '请选择有效日期、最长 31 天的报告窗口和 1 至 30 份复核来源。'
        return
      }
      pending = {
        body: {
          template: kind.value,
          start_date: start.value,
          end_date_exclusive: windowEnd.value,
          reviews,
        },
        key: crypto.randomUUID(),
      }
    }
    try {
      result.value = await batchApi.create(
        props.project,
        pending.body,
        pending.key,
        props.csrf!,
        abort.signal,
      )
      pending = null
      uncertain.value = false
      selected.value = []
      await reload()
    } catch (e) {
      if (e instanceof ApiFailure && e.status > 0 && e.status < 500 && e.status !== 429) {
        pending = null
        uncertain.value = false
      } else uncertain.value = !!pending
      throw e
    }
  })
}
function retry(ordinal: number) {
  if (!result.value || !props.csrf) return
  const id = result.value.id
  void run(async () => {
    result.value = await batchApi.retry(props.project, id, [ordinal], props.csrf!, abort.signal)
  })
}
const day = (value: string) =>
  new Date(value).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' })
onBeforeUnmount(() => abort.abort())
</script>
<template>
  <section aria-label="周期报告">
    <button type="button" :aria-expanded="open" @click="toggle">日报与周期批量报告</button>
    <template v-if="open">
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="busy" role="status">正在读取或生成…</p>
      <form @submit.prevent="create">
        <fieldset :disabled="busy || uncertain">
          <legend>生成周期草稿</legend>
          <label
            >模板<select v-model="kind">
              <option value="daily">日报</option>
              <option value="periodic">周期报告</option>
            </select></label
          >
          <label
            >{{ kind === 'daily' ? '日报日期' : '起始日期'
            }}<input v-model="start" type="date" required
          /></label>
          <label v-if="kind === 'periodic'"
            >结束日期（不含）<input v-model="end" type="date" required
          /></label>
          <p v-if="start && windowEnd">
            北京时间 {{ start }} 00:00 至 {{ windowEnd }} 00:00（不含），已选
            {{ selected.length }} 份来源。
          </p>
          <p v-else>按北京时间和任务到期日冻结明细。日报取一天，周期报告最长 31 天。</p>
          <label v-for="s in sources" :key="s.review_id"
            ><input type="checkbox" v-model="selected" :value="s.review_id" />{{ s.review_id }} ·
            v{{ s.version }} · {{ reviewStateNames[s.state] }} · {{ s.professional_scope }} ·
            {{ day(s.created_at) }}</label
          >
          <button v-if="after" type="button" @click="run(() => loadSource(true))">
            更多复核来源
          </button>
          <button type="submit">按所选来源生成草稿</button>
        </fieldset>
      </form>
      <button v-if="uncertain" :disabled="busy" @click="create">使用原请求核对批次</button>
      <h3>已生成批次</h3>
      <button :disabled="busy" @click="run(() => reload())">刷新批次</button>
      <ul>
        <li v-for="b in batches" :key="b.id">
          <button
            :disabled="busy"
            @click="
              run(async () => {
                result = await batchApi.read(project, b.id, abort.signal)
              })
            "
          >
            {{ day(b.start) }} 至 {{ day(b.end) }} · {{ b.id }}
          </button>
        </li>
      </ul>
      <button v-if="next" @click="run(() => reload(true))">更多批次</button>
      <article v-if="result">
        <h3>批次明细</h3>
        <p>{{ result.id }} · {{ result.digest }}</p>
        <p>
          计划项 {{ result.stats.denominator }} · 已核覆盖 {{ result.stats.numerator ?? '待核对' }}
        </p>
        <p v-if="result.stats.reviews">
          待复核 {{ result.stats.reviews.pending }} /
          {{ result.stats.reviews.rows.length }} 份可读巡检复核记录
        </p>
        <p v-else>此历史快照未采集复核数量。</p>
        <ul>
          <li v-for="i in result.items" :key="i.ordinal">
            {{ i.review }} · v{{ i.reviewVersion }} ·
            {{ { pending: '待生成', succeeded: '草稿已生成', failed: '生成失败' }[i.state] }}
            <RouterLink
              v-if="i.report"
              :to="{
                name: 'report-version',
                params: { projectId: project, reportId: i.report, version: i.version },
              }"
              >查看报告</RouterLink
            >
            <button v-else :disabled="busy" @click="retry(i.ordinal)">重试此项</button>
            {{ i.error || '' }}
          </li>
        </ul>
        <details>
          <summary>冻结的统计明细</summary>
          <ul>
            <li v-for="(row, i) in result.stats.rows" :key="i">
              {{ row.point }} · {{ row.included ? '纳入' : '排除' }} ·
              {{ reasons[row.reason] || row.reason }}
            </li>
          </ul>
          <ul v-if="result.stats.reviews">
            <li v-for="r in result.stats.reviews.rows" :key="r.review">
              <RouterLink
                :to="{
                  name: 'review-version',
                  params: { projectId: project, reviewId: r.review, version: r.version },
                }"
              >
                {{ reviewStates[r.state] }} · {{ r.review }} · v{{ r.version }}
              </RouterLink>
            </li>
          </ul>
        </details>
      </article>
    </template>
  </section>
</template>
<style scoped>
section {
  margin-block: 1rem;
}
fieldset {
  display: grid;
  gap: 0.5rem;
  max-height: 38rem;
  overflow: auto;
}
article,
li {
  overflow-wrap: anywhere;
}
button {
  margin: 0.15rem;
}
</style>
