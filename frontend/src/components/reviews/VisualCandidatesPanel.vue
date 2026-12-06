<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { visionApi, type VisualCandidate } from '../../services/vision-candidates.ts'
import { failureFeedback } from '../../services/transport.ts'
const props = defineProps<{
  project: string
  capture: string
  file: string
  csrf: string
  writable: boolean
}>()
const emit = defineEmits<{ adopt: [note: string] }>()
const page = shallowRef<Awaited<ReturnType<typeof visionApi.read>> | null>(null)
const error = ref(''),
  busy = ref(false),
  question = ref('石砌体表面裂纹应补充哪些检查依据？'),
  material = ref('石材')
const bandLabels = { candidate: '待复核候选', recheck: '灰区待复测', not_detected: '本模型未检出' }
const states = {
  queued: '已排队',
  running: '正在执行',
  succeeded: '执行完成',
  failed: '执行失败',
  cancelled: '已取消',
}
const outcomes: Record<string, string> = {
  succeeded: '完成',
  no_supporting_sources: '缺少依据',
  access_unavailable: '当前无可用依据',
  unavailable: '暂不可用',
}
let owner = new AbortController(),
  timer: ReturnType<typeof setTimeout> | undefined
let attempt: { input: string; key: string } | undefined
function keyFor(input: string) {
  if (attempt?.input !== input) attempt = { input, key: crypto.randomUUID() }
  return attempt.key
}
async function refresh(action?: 'start' | 'retry', job?: { id: string; version: string }) {
  if (busy.value) return
  clearTimeout(timer)
  const signal = owner.signal
  busy.value = true
  error.value = ''
  try {
    if (action === 'start') {
      await visionApi.submit(
        props.project,
        props.capture,
        question.value,
        material.value,
        props.csrf,
        keyFor(JSON.stringify([props.capture, question.value, material.value])),
        signal,
      )
      attempt = undefined
    } else if (action === 'retry' && job) {
      await visionApi.retry(
        props.project,
        job.id,
        job.version,
        props.csrf,
        keyFor(job.id + ':' + job.version),
        signal,
      )
      attempt = undefined
    }
    const next = await visionApi.read(props.project, props.capture, props.file, signal)
    if (signal.aborted) return
    page.value = next
    if (next.runs.some((r) => r.status === 'queued' || r.status === 'running'))
      timer = setTimeout(() => void refresh(), 1800)
  } catch (e) {
    if (!signal.aborted) {
      page.value = null
      error.value = failureFeedback(e).message
    }
  } finally {
    if (!signal.aborted) busy.value = false
  }
}
watch(
  () => [props.project, props.capture, props.file],
  () => {
    owner.abort()
    owner = new AbortController()
    clearTimeout(timer)
    attempt = undefined
    page.value = null
    error.value = ''
    busy.value = false
  },
  { flush: 'sync' },
)
onBeforeUnmount(() => {
  owner.abort()
  clearTimeout(timer)
})
function adopt(item: VisualCandidate) {
  if (!props.writable) return
  const refs = item.reading?.citations
    .map((c) => `${c.document_id}/v${c.version}/片段${c.ordinal}`)
    .join('、')
  emit(
    'adopt',
    `原图 ${props.file}，视觉任务 ${item.job_id}，模型 ${item.result.model}，${bandLabels[item.result.band]}。依据：${refs || '需补证'}。`,
  )
}
</script>
<template>
  <section aria-label="视觉复核参考">
    <h4>视觉复核参考</h4>
    <button type="button" :disabled="busy" @click="refresh()">读取候选及任务进度</button>
    <span v-if="busy" role="status">读取中…</span>
    <p v-if="error" role="alert">{{ error }} 可继续填写人工复核意见。</p>
    <template v-if="page">
      <p v-if="!page.items.length && !page.runs.length">这张原图还没有可读的视觉结果。</p>
      <p v-for="r in page.runs" :key="r.id">
        {{ states[r.status] }} · {{ r.id }}
        <span v-if="r.error">{{ r.error }}</span>
        <button
          v-if="writable && r.status === 'failed'"
          type="button"
          :disabled="busy"
          @click="refresh('retry', r)"
        >
          重试任务
        </button>
      </p>
      <article v-for="i in page.items" :key="i.job_id">
        <strong>{{ bandLabels[i.result.band] }}</strong>
        <p>
          整幅影像 · 原始分数 {{ i.result.score.toFixed(3) }} · {{ i.result.model }} ·
          {{ i.result.threshold }}
        </p>
        <ul v-if="i.stages">
          <li v-for="s in i.stages" :key="s.name">
            {{ s.name === 'visual_inference' ? '影像推理' : '知识与规则' }} ·
            {{ outcomes[s.outcome] || s.outcome }} · {{ s.elapsed_ms }} ms
          </li>
        </ul>
        <template v-if="i.reading">
          <p v-for="r in i.reading.requests" :key="r">{{ r }}</p>
          <p v-for="(h, n) in i.reading.hints" :key="n">规则提示：{{ h }}</p>
          <RouterLink
            v-for="c in i.reading.citations"
            :key="c.document_id + c.version + c.ordinal"
            :to="{
              name: 'knowledge-citation',
              params: {
                projectId: project,
                documentId: c.document_id,
                version: c.version,
                ordinal: c.ordinal,
              },
            }"
            >查看依据 v{{ c.version }} · 片段 {{ c.ordinal }}</RouterLink
          >
        </template>
        <button v-if="writable" type="button" :disabled="busy" @click="adopt(i)">
          带入可编辑的复核意见
        </button>
      </article>
      <form v-if="writable" @submit.prevent="refresh('start')">
        <label>检索问题<input v-model.trim="question" required maxlength="200" /></label>
        <label>资料材质<input v-model.trim="material" required maxlength="200" /></label>
        <button :disabled="busy || !question || !material">提交受限影像分析</button>
      </form>
    </template>
  </section>
</template>
