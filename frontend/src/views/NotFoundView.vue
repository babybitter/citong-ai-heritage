<script setup lang="ts">
import { RouterLink } from 'vue-router'
import BrandMark from '../components/shell/BrandMark.vue'
</script>
<template>
  <main class="ct-standalone">
    <BrandMark />
    <h1>找不到这个页面</h1>
    <p>地址可能有误，或此页面尚未开放。请从工作空间选择可访问的入口。</p>
    <RouterLink class="ct-primary-link" to="/">返回工作空间</RouterLink>
  </main>
</template>
