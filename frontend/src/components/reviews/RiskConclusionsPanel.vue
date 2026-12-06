<script setup lang="ts">
import { onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import type { Review, SourceRef } from '../../services/review-workbench.ts'
import { readConclusions } from '../../services/risk-conclusions.ts'
import { failureFeedback } from '../../services/transport.ts'
const props = defineProps<{ project: string; review: Review; source: SourceRef }>()
const data = shallowRef<Awaited<ReturnType<typeof readConclusions>> | null>(null),
  error = shallowRef<unknown>(null),
  busy = ref(false)
let request: AbortController | null = null
async function read(asExport = false) {
  request?.abort()
  const ctrl = new AbortController()
  request = ctrl
  busy.value = true
  error.value = null
  try {
    const value = await readConclusions(
      props.project,
      props.review,
      props.source,
      asExport,
      ctrl.signal,
    )
    if (ctrl.signal.aborted) return
    if (asExport) {
      const url = URL.createObjectURL(
        new Blob([JSON.stringify(value, null, 2) + '\n'], { type: 'application/json' }),
      )
      const a = document.createElement('a')
      a.href = url
      a.download =
        '巡检风险记录-' + value.observation_id + '-v' + value.observation_version + '.json'
      a.click()
      setTimeout(() => URL.revokeObjectURL(url), 0)
    } else data.value = value
  } catch (failure) {
    if (!ctrl.signal.aborted) {
      data.value = null
      error.value = failure
    }
  } finally {
    if (request === ctrl) busy.value = false
  }
}
watch(
  () => [
    props.project,
    props.review.review_id,
    props.review.version,
    props.source.observation_id,
    props.source.observation_version,
  ],
  () => {
    data.value = null
    void read()
  },
  { immediate: true },
)
onBeforeUnmount(() => request?.abort())
</script>
<template>
  <section aria-label="人工风险与模型结果">
    <h4>人工风险与模型结果</h4>
    <p v-if="error" role="alert">
      {{ failureFeedback(error).message }} <button type="button" @click="read()">重新读取</button>
    </p>
    <template v-if="data"
      ><p>{{ data.interpretation.human }}</p>
      <article v-for="row in data.expert_opinions" :key="row.decision_id">
        <p>{{ row.risk_opinion }}</p>
        <p>专业依据：{{ row.basis }}</p>
        <p v-if="row.change_description">人工记录的变化：{{ row.change_description }}</p>
        <p>专家 {{ row.expert_account_id }} · {{ row.created_at }} · 决定 {{ row.decision_id }}</p>
      </article>
      <p>{{ data.interpretation.model }}</p>
      <article v-for="run in data.model_runs" :key="run.id">
        <strong>{{ run.model_name }} · {{ run.model_version }}</strong>
        <p>
          {{ run.run_key }} · {{ run.created_at }} ·
          {{
            { completed: '已运行', failed: '运行失败', inconclusive: '结果不确定' }[run.run_state]
          }}
          ·
          {{
            { unknown: '质量尚未核实', usable: '输入可用', insufficient: '输入质量不足' }[
              run.input_quality
            ]
          }}
        </p>
        <p v-if="run.failure_reason">{{ run.failure_reason }}</p>
        <ul>
          <li v-for="c in run.candidates" :key="c.candidate_id">
            {{ c.label || c.candidate_key }} ·
            {{ c.confidence === null ? '无置信度记录' : '模型置信度 ' + c.confidence }}
          </li>
        </ul>
      </article>
      <p>{{ data.interpretation.confidence_meaning }} {{ data.interpretation.scope }}</p>
      <button type="button" :disabled="busy" @click="read(true)">导出此版本风险记录</button>
    </template>
  </section>
</template>
