<script setup lang="ts">
import { computed, onBeforeUnmount, watch } from 'vue'
import type { Observation } from '../../services/conditions.ts'
import { readObservationReviews, reviewLabels } from '../../services/observation-reviews.ts'
import { createObservationReviewController } from '../../domain/observation-reviews.ts'
import { timeText } from '../../domain/conditions.ts'
import { ApiFailure, failureFeedback } from '../../services/transport.ts'

const props = defineProps<{
  observation: Observation
  projectId: string
  scopeKey: string
  disabled: boolean
}>()
const emit = defineEmits<{ restricted: [error: ApiFailure] }>()
const reviews = createObservationReviewController(readObservationReviews, (error) =>
  emit('restricted', error),
)
watch(
  () => [
    props.scopeKey,
    props.projectId,
    props.observation.observation_id,
    props.observation.version,
    props.observation.snapshot_id,
    props.observation.manifest_sha256,
  ],
  () => reviews.reset(props.scopeKey, props.projectId, props.observation),
  { immediate: true, flush: 'sync' },
)
const items = computed(() =>
  [...(reviews.state.data?.items ?? [])].sort(
    (a, b) => Date.parse(b.decision.created_at) - Date.parse(a.decision.created_at),
  ),
)
const feedback = computed(() => (reviews.state.error ? failureFeedback(reviews.state.error) : null))
onBeforeUnmount(() => reviews.dispose())
</script>

<template>
  <section class="opinions" aria-label="包含本观察版本的巡检复核意见">
    <h5>专业复核意见</h5>
    <p class="meta">
      展示来源中包含本观察版本及证据快照的巡检复核意见；一次复核可能覆盖多条观察，不代表逐图诊断。
    </p>
    <p v-if="reviews.state.status === 'idle'" class="meta">尚未读取本观察版本的意见。</p>
    <p v-if="reviews.state.pending" role="status">正在核对当前读取权限与意见版本…</p>
    <p v-if="feedback" role="alert">
      {{ feedback.message }}
      <span v-if="reviews.state.data">以下为上次已读取内容，尚未完成本次核对。</span>
    </p>
    <p v-if="reviews.state.status === 'empty'" role="status">
      当前权限下没有可读取的匹配意见；这不代表该观察已通过专业确认。
    </p>
    <article v-for="item in items" :key="item.decision.id" class="opinion">
      <strong>{{ reviewLabels[item.decision.outcome] }}</strong>
      <p class="meta">签认记录时间：{{ timeText(item.decision.created_at) }}</p>
      <p class="opinion-text">{{ item.decision.opinion }}</p>
      <p class="opinion-text">理由：{{ item.decision.reason }}</p>
      <p class="meta identifier">专家账号：{{ item.decision.expert_account_id }}</p>
      <p class="meta">专业范围：{{ item.decision.professional_scope }}</p>
      <p class="meta">该次巡检复核共覆盖 {{ item.review.sources.length }} 条精确观察。</p>
      <p v-if="item.current_review_version !== item.review.version" class="history-notice">
        这是复核 v{{ item.review.version }} 的历史意见。当前复核为 v{{
          item.current_review_version
        }}，状态：{{ reviewLabels[item.current_review_state] }}；原意见保留，不能当作新的签认。
      </p>
      <p v-else class="meta">当前复核状态：{{ reviewLabels[item.current_review_state] }}。</p>
      <ul v-if="item.decision.missing_items.length">
        <li v-for="missing in item.decision.missing_items" :key="missing.point_id">
          点位 {{ missing.point_id }}：{{ missing.requirement }}
        </li>
      </ul>
      <details>
        <summary>意见与来源版本</summary>
        <p class="identifier">复核 {{ item.review.review_id }} / v{{ item.review.version }}</p>
        <p class="identifier">决定 {{ item.decision.id }}</p>
        <p class="identifier">证据指纹 {{ item.decision.evidence_fingerprint }}</p>
        <p class="identifier">观察 {{ observation.observation_id }} / v{{ observation.version }}</p>
        <p class="identifier">快照 {{ observation.snapshot_id }}</p>
        <p class="identifier">快照摘要 {{ observation.manifest_sha256 }}</p>
        <ul>
          <li v-for="source in item.review.sources" :key="source.observation_id" class="identifier">
            复核来源：{{ source.observation_id }} / v{{ source.observation_version }}
          </li>
        </ul>
      </details>
    </article>
    <p v-if="reviews.state.data?.next_cursor" class="meta">还有匹配意见可继续读取。</p>
    <button
      v-if="!reviews.state.data || reviews.state.data.next_cursor"
      type="button"
      :disabled="disabled || reviews.state.pending || !scopeKey"
      @click="reviews.next"
    >
      {{
        reviews.state.pending
          ? '正在读取…'
          : feedback
            ? '重试读取意见'
            : reviews.state.data
              ? '继续读取匹配意见'
              : '读取本观察版本的复核意见'
      }}
    </button>
  </section>
</template>

<style scoped>
.opinions {
  margin-top: 20px;
  border-top: 1px solid var(--ct-border);
  padding-top: 16px;
}
h5 {
  margin: 0;
  font-size: 15px;
}
p {
  margin: 8px 0;
}
.meta {
  font-size: 13px;
  color: var(--ct-muted);
}
.identifier {
  font-size: 12px;
  overflow-wrap: anywhere;
  font-family: ui-monospace, monospace;
}
.opinion {
  margin: 12px 0;
  padding: 12px;
  background: var(--ct-background);
  border-radius: 8px;
}
.opinion-text {
  white-space: pre-wrap;
}
.history-notice {
  border-left: 3px solid var(--ct-brand);
  padding-left: 10px;
  font-size: 13px;
}
summary {
  min-height: 44px;
  cursor: pointer;
  padding: 8px 0;
}
</style>
