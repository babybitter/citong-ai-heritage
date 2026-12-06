<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
const props = withDefaults(
  defineProps<{
    pending?: boolean
    disabled?: boolean
    submitLabel?: string
    cancelLabel?: string
  }>(),
  { pending: false, disabled: false, submitLabel: '保存', cancelLabel: '取消' },
)
defineEmits<{ cancel: [] }>()
const controls = ref<HTMLElement>()
const status = ref<HTMLElement>()
const attempted = ref(false)
watch(
  () => props.pending,
  async (pending) => {
    if (!pending) return
    attempted.value = true
    const ownedFocus =
      typeof document !== 'undefined' && controls.value?.contains(document.activeElement)
    if (ownedFocus) {
      await nextTick()
      if (props.pending) status.value?.focus()
    }
  },
  { flush: 'sync' },
)
</script>
<template>
  <div ref="controls" class="ct-form-actions" :aria-busy="pending">
    <button class="ct-primary-button" type="submit" :disabled="disabled || pending">
      {{ pending ? '正在提交…' : submitLabel }}
    </button>
    <button type="button" :disabled="pending" @click="$emit('cancel')">{{ cancelLabel }}</button>
    <span ref="status" role="status" aria-live="polite" tabindex="-1">{{
      pending ? '请等待确认结果，勿重复提交。' : attempted ? '请求已结束，请查看处理结果。' : ''
    }}</span>
  </div>
</template>
<style scoped>
.ct-form-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}
span {
  font-size: 14px;
  color: var(--ct-muted);
}
@media (max-width: 520px) {
  button {
    flex: 1 1 100%;
  }
}
</style>
