<script setup lang="ts">
import { computed } from 'vue'
import { CircleAlert, LockKeyhole, Search, Clock3, Info } from '@lucide/vue'
import type { LoadState } from '../../domain/async-resource.ts'
const props = withDefaults(
  defineProps<{
    state: LoadState
    title?: string
    message?: string
    retryable?: boolean
    pending?: boolean
    requestId?: string
  }>(),
  { retryable: false, pending: false },
)
defineEmits<{ retry: [] }>()
const content = computed(
  () =>
    (
      ({
        idle: ['等待查询', '选择当前项目与查询范围后读取。', Info],
        loading: ['正在读取', '请稍候。', Clock3],
        ready: ['已读取', '以下内容来自当前查询。', Info],
        empty: ['当前范围没有记录', '可调整筛选条件；没有记录不代表不存在病害。', Search],
        stale: ['内容尚未更新', '以下保留上次读取的内容，请刷新后再操作。', Clock3],
        failed: ['读取未完成', '请检查连接后重试。', CircleAlert],
        denied: ['当前内容不可访问', '请返回已授权的工作区或联系项目管理员。', LockKeyhole],
      }) as const
    )[props.state],
)
</script>
<template>
  <section class="ct-capability" :aria-busy="pending || state === 'loading'">
    <component :is="content[2]" :size="24" aria-hidden="true" />
    <div class="ct-capability__body">
      <div role="status" aria-live="polite" aria-atomic="true">
        <h3>{{ title || content[0] }}</h3>
        <p>{{ message || content[1] }}</p>
        <p v-if="requestId" class="ct-meta">请求编号：{{ requestId }}</p>
      </div>
      <button v-if="retryable" type="button" :disabled="pending" @click="$emit('retry')">
        {{ pending ? '正在重试…' : '重新读取' }}
      </button>
    </div>
  </section>
</template>
<style scoped>
.ct-capability {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 20px;
  border: 1px solid var(--ct-border);
  border-radius: 12px;
  background: var(--ct-surface);
}
.ct-capability > svg {
  flex: none;
  color: var(--ct-muted);
  margin-top: 4px;
}
.ct-capability__body {
  min-width: 0;
  overflow-wrap: anywhere;
}
h3 {
  font-size: 16px;
  margin: 0;
}
p {
  margin: 6px 0 12px;
  color: var(--ct-muted);
}
.ct-meta {
  font-size: 13px;
}
</style>
