<script setup lang="ts">
import { CircleCheck, CircleAlert, Clock3, Info, Minus } from '@lucide/vue'
withDefaults(
  defineProps<{
    label: string
    tone?: 'neutral' | 'information' | 'pending' | 'success' | 'error'
  }>(),
  { tone: 'neutral' },
)
const icons = {
  neutral: Minus,
  information: Info,
  pending: Clock3,
  success: CircleCheck,
  error: CircleAlert,
}
</script>
<template>
  <span class="ct-status-tag" :class="`ct-status-tag--${tone}`">
    <component :is="icons[tone]" :size="16" :stroke-width="2" aria-hidden="true" />
    <span>{{ label }}</span>
  </span>
</template>
<style scoped>
.ct-status-tag {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  max-width: 100%;
  border: 1px solid currentColor;
  padding: 3px 8px;
  border-radius: 6px;
  font-size: 13px;
  color: var(--ct-neutral);
  overflow-wrap: anywhere;
}
.ct-status-tag svg {
  flex: none;
}
.ct-status-tag--information {
  color: var(--ct-information);
}
.ct-status-tag--pending {
  color: var(--ct-pending);
}
.ct-status-tag--success {
  color: var(--ct-success);
}
.ct-status-tag--error {
  color: var(--ct-error);
}
</style>
