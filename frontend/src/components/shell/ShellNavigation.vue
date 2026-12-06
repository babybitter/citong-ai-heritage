<script setup lang="ts">
import type { AuthorizedNavigationEntry } from './contracts'
defineProps<{ entries: readonly AuthorizedNavigationEntry[]; blocked?: boolean }>()
const emit = defineEmits<{ navigate: [key: string] }>()
</script>

<template>
  <nav aria-label="项目导航">
    <ul class="ct-navigation">
      <li v-for="entry in entries" :key="entry.key">
        <button
          type="button"
          :aria-current="entry.current ? 'page' : undefined"
          :aria-disabled="blocked || undefined"
          @click="!blocked && emit('navigate', entry.key)"
        >
          {{ entry.label }}
        </button>
      </li>
    </ul>
    <p v-if="entries.length === 0" class="ct-navigation__empty">当前项目没有可用入口。</p>
  </nav>
</template>

<style scoped>
.ct-navigation {
  margin: 0;
  padding: 0;
  list-style: none;
}
.ct-navigation li + li {
  margin-top: 4px;
}
.ct-navigation button {
  width: 100%;
  padding: 12px 16px;
  text-align: left;
  border: 0;
  border-radius: var(--ct-radius-control);
  color: var(--ct-muted);
  background: transparent;
  overflow-wrap: anywhere;
}
.ct-navigation button[aria-current='page'] {
  color: var(--ct-surface);
  background: var(--ct-brand);
  font-weight: 600;
}
.ct-navigation button:not([aria-current='page']):hover {
  background: var(--ct-background);
  color: var(--ct-text);
}
.ct-navigation__empty {
  color: var(--ct-muted);
  font-size: var(--ct-font-label);
}
</style>
