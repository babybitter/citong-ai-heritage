<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { createLatestResource } from '../../domain/async-resource.ts'
import { readSpatialReference } from '../../services/spatial-reference.ts'
import { failureFeedback } from '../../services/transport.ts'

const props = defineProps<{ project: string; asset: string; version: string }>()
const open = ref(false)
const wholeArea = ref(false)
const resource = createLatestResource<Awaited<ReturnType<typeof readSpatialReference>>>()
const reference = computed(() => resource.state.data)
const candidates = computed(
  () => reference.value?.features.filter((f) => f.status === 'proposed_for_field_check') ?? [],
)
function load() {
  void resource.load((signal) =>
    readSpatialReference(props.project, props.asset, props.version, signal),
  )
}
function toggle() {
  open.value = !open.value
  wholeArea.value = false
  if (open.value) load()
  else resource.cancel(true)
}
watch(
  () => [props.project, props.asset, props.version],
  () => {
    open.value = false
    resource.cancel(true)
  },
  { flush: 'sync' },
)
onBeforeUnmount(resource.dispose)
const projected = computed(() => {
  if (!reference.value) return []
  let west = Infinity,
    east = -Infinity,
    south = Infinity,
    north = -Infinity
  const visibleBounds =
    !wholeArea.value && candidates.value.length ? candidates.value : reference.value.features
  for (const f of visibleBounds)
    for (const path of f.paths)
      for (const [lng, lat] of path) {
        west = Math.min(west, lng)
        east = Math.max(east, lng)
        south = Math.min(south, lat)
        north = Math.max(north, lat)
      }
  const k = Math.cos((((north + south) / 2) * Math.PI) / 180)
  const scale = Math.min(
    352 / Math.max((east - west) * k, 1e-9),
    204 / Math.max(north - south, 1e-9),
  )
  function screen(lng: number, lat: number) {
    return {
      x: 200 + (lng - (east + west) / 2) * k * scale,
      y: 124 - (lat - (north + south) / 2) * scale,
    }
  }
  return reference.value.features.map((f) => {
    const commands = f.paths.map(
      (path) =>
        path
          .map(([lng, lat], i) => {
            const { x, y } = screen(lng, lat)
            return (i ? 'L' : 'M') + x.toFixed(2) + ' ' + y.toFixed(2)
          })
          .join(' ') + (f.kind === 'Polygon' ? ' Z' : ''),
    )
    const line = f.paths[0]!
    const anchor =
      f.status === 'proposed_for_field_check' && line.length === 2
        ? screen((line[0]![0] + line[1]![0]) / 2, (line[0]![1] + line[1]![1]) / 2)
        : null
    return { ...f, d: commands.join(' '), anchor }
  })
})
</script>

<template>
  <section class="archive-reference" aria-label="档案空间参照">
    <button type="button" :aria-expanded="open" @click="toggle">
      {{ open ? '收起空间参照' : '查看公开空间参照与拟核位置' }}
    </button>
    <template v-if="open">
      <p v-if="resource.state.pending" role="status">正在读取此版档案关联的空间资料…</p>
      <p v-else-if="resource.state.error" role="alert">
        {{ failureFeedback(resource.state.error).message }}
        <button type="button" @click="load">重新读取空间资料</button>
      </p>
      <p v-else-if="!reference">此版档案尚未关联公开空间资料。</p>
      <template v-else>
        <p>{{ reference.note }}</p>
        <button v-if="candidates.length" type="button" @click="wholeArea = !wholeArea">
          {{ wholeArea ? '聚焦拟核位置' : '查看街区全图' }}
        </button>
        <svg viewBox="0 0 400 248" role="img" aria-label="公开参照与拟核侧边位置图，北向上">
          <text x="10" y="18">北 ↑</text>
          <path
            v-for="f in projected"
            :key="f.id"
            :d="f.d"
            :class="{
              candidate: f.status === 'proposed_for_field_check',
              area: f.kind === 'Polygon',
            }"
            fill-rule="evenodd"
          >
            <title>{{ f.label }}</title>
          </path>
          <template v-for="f in projected" :key="f.id">
            <text v-if="f.anchor" :x="f.anchor.x" :y="f.anchor.y - 6" text-anchor="middle">
              {{ f.id }}
            </text>
          </template>
        </svg>
        <small
          >{{ reference.attribution }} ·
          <a :href="reference.license" target="_blank" rel="noopener noreferrer">数据许可</a></small
        >
        <ul>
          <li v-for="f in reference.features" :key="f.id">
            <strong
              >{{ f.status === 'proposed_for_field_check' ? '拟核位置' : '公开空间参照' }} ·
              {{ f.label }}</strong
            >
            <p>
              {{ f.basis }}
              <a :href="f.source" target="_blank" rel="noopener noreferrer">核对来源</a>
            </p>
          </li>
        </ul>
        <p>本组资料未绑定实测观察点。楼层、现场坐标与定位误差均待核对。</p>
      </template>
    </template>
  </section>
</template>

<style scoped>
.archive-reference {
  margin-top: 1rem;
}
svg {
  display: block;
  width: min(100%, 32rem);
  border: 1px solid var(--ct-border);
  background: var(--ct-surface);
}
svg path {
  fill: none;
  stroke: var(--ct-brand);
  stroke-width: 2;
}
svg .area {
  fill: var(--ct-brand);
  fill-opacity: 0.1;
}
svg .candidate {
  fill: none;
  stroke: #a85200;
  stroke-dasharray: 6 3;
  stroke-width: 4;
}
svg text {
  font-size: 12px;
  fill: currentColor;
  paint-order: stroke;
  stroke: var(--ct-surface);
  stroke-width: 3px;
}
li {
  margin-block: 0.6rem;
}
li p {
  margin: 0.2rem 0;
}
</style>
