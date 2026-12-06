<script setup lang="ts">
import { computed, useId } from 'vue'
import { Camera } from '@lucide/vue'
import StatusTag from './StatusTag.vue'
import { UUID } from '../../services/transport.ts'
export interface CaptureItem {
  id: string
  name: string
  state: 'selected' | 'queued' | 'uploading' | 'received' | 'failed'
  progress?: number | null
  evidenceId?: string
  retryable?: boolean
  message?: string
}
const props = withDefaults(
  defineProps<{
    items: readonly CaptureItem[]
    available: boolean
    pending?: boolean
    accept?: string
  }>(),
  { pending: false, accept: 'image/jpeg,image/png,image/webp' },
)
defineEmits<{ select: [files: File[]]; retry: [id: string] }>()
const id = useId()
const labels = {
  selected: '已选择，尚未上传',
  queued: '等待上传',
  uploading: '正在传输',
  received: '服务端已接收',
  failed: '接收失败',
}
const busy = computed(() => props.pending || props.items.some((item) => item.state === 'uploading'))
function progress(value: number | null | undefined) {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 && value <= 100
    ? value
    : null
}
</script>
<template>
  <section class="ct-capture" :aria-busy="busy" :aria-labelledby="`${id}-title`">
    <h3 :id="`${id}-title`"><Camera :size="20" aria-hidden="true" />图片采集</h3>
    <p :id="`${id}-help`">选择、传输、服务端接收是不同阶段。接收图片后仍需保存观察并提交复核。</p>
    <p v-if="!available" role="status">图片接收服务尚未开放。</p>
    <label :for="`${id}-files`">选择图片</label>
    <input
      :id="`${id}-files`"
      type="file"
      multiple
      :accept="accept"
      :disabled="!available || busy"
      :aria-describedby="`${id}-help`"
      @change="
        (event) => {
          const input = event.target as HTMLInputElement
          $emit('select', Array.from(input.files ?? []))
          input.value = ''
        }
      "
    />
    <ul aria-live="polite">
      <li v-for="item in items" :key="item.id">
        <strong>{{ item.name }}</strong>
        <StatusTag
          :label="
            item.state === 'received' && !UUID.test(item.evidenceId ?? '')
              ? '接收结果待确认（缺少有效证据编号）'
              : labels[item.state]
          "
          :tone="
            item.state === 'failed'
              ? 'error'
              : item.state === 'received'
                ? 'information'
                : 'pending'
          "
        />
        <template v-if="item.state === 'uploading'"
          ><progress
            v-if="progress(item.progress) !== null"
            :value="progress(item.progress)!"
            max="100"
            :aria-label="`${item.name}传输进度`"
          /><span v-else>传输进度未知</span></template
        >
        <span v-if="item.evidenceId && item.state === 'received'"
          >证据编号：{{ item.evidenceId }}</span
        >
        <span v-if="item.message">{{ item.message }}</span>
        <button
          v-if="item.state === 'failed' && item.retryable && available"
          type="button"
          :disabled="busy"
          @click="$emit('retry', item.id)"
        >
          重试接收 {{ item.name }}
        </button>
      </li>
    </ul>
  </section>
</template>
<style scoped>
.ct-capture {
  min-width: 0;
}
h3 {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 18px;
  margin: 0 0 12px;
}
p {
  color: var(--ct-muted);
}
label {
  display: block;
  font-size: 14px;
  margin-bottom: 8px;
}
input {
  max-width: 100%;
  width: 100%;
  font-size: 14px;
}
ul {
  list-style: none;
  padding: 0;
  margin: 16px 0 0;
}
li {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  padding: 16px 0;
  border-top: 1px solid var(--ct-border);
  overflow-wrap: anywhere;
}
li strong,
li > span:not(.ct-status-tag) {
  flex-basis: 100%;
  min-width: 0;
}
li span {
  font-size: 14px;
}
progress {
  accent-color: var(--ct-brand);
  max-width: 100%;
}
</style>
