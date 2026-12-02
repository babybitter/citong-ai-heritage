<!--
  Layout adapted from Art-Design-Pro ArtStatsCard, commit
  f3aaf58eec1a0e988f162352c33862327a484f95; Copyright (c) 2025 SuperManTT.
  MIT license and original source are retained under third_party/art-design-pro/.
  Removed count animation, global icons and Tailwind dependencies.
-->
<script setup lang="ts">
defineProps<{ title: string; value: string; description: string }>()
</script>

<template>
  <section class="stats-card">
    <h2>{{ title }}</h2>
    <p class="value">{{ value }}</p>
    <p class="description">{{ description }}</p>
  </section>
</template>

<style scoped>
.stats-card {
  padding: 24px;
  background: var(--ct-surface);
  border: 1px solid var(--ct-border);
  border-radius: var(--ct-panel-radius);
}
h2 {
  font-size: 16px;
  margin: 0;
  font-weight: 500;
}
.value {
  margin: 12px 0;
  font-size: 24px;
  font-weight: 600;
}
.description {
  color: var(--ct-muted);
  font-size: 14px;
  line-height: 1.6;
  margin: 0;
}
</style>
