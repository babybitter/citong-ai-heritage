<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{
  id: string
  label: string
  help?: string
  error?: string
  required?: boolean
}>()
const describedBy = computed(
  () =>
    [props.help ? `${props.id}-help` : '', props.error ? `${props.id}-error` : '']
      .filter(Boolean)
      .join(' ') || undefined,
)
</script>
<template>
  <div class="ct-form-field">
    <label :for="id"
      >{{ label }} <span v-if="required" class="ct-form-field__required">（必填）</span></label
    >
    <slot
      :control-attrs="{
        id,
        'aria-describedby': describedBy,
        'aria-invalid': error ? true : undefined,
        required,
      }"
    />
    <p v-if="help" :id="`${id}-help`" class="ct-form-field__help">{{ help }}</p>
    <p v-if="error" :id="`${id}-error`" class="ct-form-field__error" role="alert">{{ error }}</p>
  </div>
</template>
<style scoped>
.ct-form-field {
  display: grid;
  gap: 6px;
  margin-bottom: 16px;
  min-width: 0;
}
label {
  font-size: 14px;
  font-weight: 600;
}
.ct-form-field__required,
.ct-form-field__help {
  color: var(--ct-muted);
  font-weight: 400;
}
p {
  margin: 0;
  font-size: 14px;
  overflow-wrap: anywhere;
}
.ct-form-field__error {
  color: var(--ct-error);
}
:slotted(input),
:slotted(textarea),
:slotted(select) {
  width: 100%;
  min-width: 0;
  padding: 10px 12px;
  border: 1px solid var(--ct-muted);
  border-radius: 8px;
  color: var(--ct-text);
  background: var(--ct-surface);
  font: inherit;
}
:slotted([aria-invalid='true']) {
  border: 2px solid var(--ct-error);
}
</style>
