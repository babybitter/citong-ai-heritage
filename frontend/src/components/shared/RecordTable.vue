<script setup lang="ts" generic="T extends { id: string }">
import CapabilityState from './CapabilityState.vue'
import type { LoadState } from '../../domain/async-resource.ts'
withDefaults(
  defineProps<{
    caption: string
    columns: readonly { key: keyof T & string; label: string }[]
    rows: readonly T[]
    state: LoadState
    pending?: boolean
    hasNext?: boolean
    evaluatedAt?: string
    errorMessage?: string
    requestId?: string
  }>(),
  { pending: false, hasNext: false },
)
defineEmits<{ next: []; retry: [] }>()
function text(value: unknown) {
  return typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean'
    ? String(value)
    : '—'
}
</script>
<template>
  <section class="ct-records" :aria-label="caption">
    <CapabilityState
      v-if="state !== 'ready'"
      :state="state"
      :pending="pending"
      :message="errorMessage"
      :request-id="requestId"
      :retryable="['failed', 'stale'].includes(state)"
      @retry="$emit('retry')"
    />
    <div
      v-if="rows.length && ['ready', 'stale'].includes(state)"
      class="ct-records__scroll"
      role="region"
      :aria-label="`${caption}，可横向滚动`"
      tabindex="0"
      :aria-busy="pending"
    >
      <table>
        <caption>
          {{
            caption
          }}
        </caption>
        <thead>
          <tr>
            <th v-for="column in columns" :key="column.key" scope="col">{{ column.label }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.id">
            <td v-for="column in columns" :key="column.key">
              <slot name="cell" :row="row" :column="column">{{ text(row[column.key]) }}</slot>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="evaluatedAt && ['ready', 'stale', 'empty'].includes(state)" class="ct-records__meta">
      读取时间：{{ evaluatedAt }} · 当前已读取 {{ rows.length }} 条
    </p>
    <button
      v-if="hasNext && ['ready', 'stale'].includes(state)"
      type="button"
      :disabled="pending"
      @click="$emit('next')"
    >
      {{ pending ? '正在读取…' : '读取下一页' }}
    </button>
  </section>
</template>
<style scoped>
.ct-records {
  min-width: 0;
  max-width: 100%;
}
.ct-records__scroll {
  max-width: 100%;
  overflow-x: auto;
  border: 1px solid var(--ct-border);
  border-radius: 8px;
}
table {
  border-collapse: collapse;
  width: 100%;
  min-width: 560px;
  table-layout: fixed;
  font-size: 14px;
  background: var(--ct-surface);
}
caption {
  text-align: left;
  font-weight: 600;
  padding: 12px 16px;
  color: var(--ct-text);
}
th {
  background: var(--ct-background);
  text-align: left;
}
th,
td {
  padding: 12px 16px;
  border-bottom: 1px solid var(--ct-border);
  overflow-wrap: anywhere;
  vertical-align: top;
  min-height: 48px;
}
.ct-records__meta {
  color: var(--ct-muted);
  font-size: 13px;
  overflow-wrap: anywhere;
}
</style>
