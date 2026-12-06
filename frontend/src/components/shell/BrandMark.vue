<script setup lang="ts">
withDefaults(
  defineProps<{
    size?: 16 | 24 | 32 | 48
    symbolApproved?: boolean
    showName?: boolean
  }>(),
  { size: 32, symbolApproved: false, showName: true },
)
</script>

<template>
  <span class="ct-brand">
    <svg
      v-if="symbolApproved"
      :width="size"
      :height="size"
      viewBox="0 0 32 32"
      fill="currentColor"
      aria-hidden="true"
      focusable="false"
    >
      <path
        v-if="size === 16"
        d="M4 12c1.2 2.4 3.2 3.8 6 3.2l6-1.7 6 1.7c2.8.6 4.8-.8 6-3.2v5c-1.6 2-3.8 2.7-6.6 2L16 17.5 10.6 19C7.8 19.7 5.6 19 4 17v-5Z"
      />
      <template v-else>
        <path d="M16 4c-3 3-3 6.5 0 9 3-2.5 3-6 0-9Z" />
        <path
          d="M8 6c0 4.4 2.2 7.2 6 8-0.3-4.2-2.2-7-6-8Zm16 0c-3.8 1-5.7 3.8-6 8 3.8-0.8 6-3.6 6-8Z"
        />
        <path
          d="M4 15c1.2 2.4 3.2 3.8 6 3.2l6-1.7 6 1.7c2.8.6 4.8-.8 6-3.2v4c-1.6 2-3.8 2.7-6.6 2L16 19.5 10.6 21C7.8 21.7 5.6 21 4 19v-4Z"
        />
      </template>
    </svg>
    <span :class="{ 'ct-brand__sr-only': !showName && symbolApproved }">刺桐智护</span>
  </span>
</template>

<style scoped>
.ct-brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--ct-brand, #176b61);
  font-size: 20px;
  font-weight: 700;
  white-space: nowrap;
}
.ct-brand svg {
  flex-shrink: 0;
}
.ct-brand__sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
  border: 0;
}
</style>
