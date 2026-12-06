<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { archivePoints, pointObservations, spatialPoints } from '../../services/spatial.ts'
import type { SpatialPoint } from '../../services/spatial.ts'
import { createCursorPager } from '../../domain/async-resource.ts'
import { createSpatialDirectory } from '../../domain/spatial-directory.ts'
import { ApiFailure, failureFeedback } from '../../services/transport.ts'
const props = defineProps<{ project: string }>()
const open = ref(false),
  archiveOnly = ref(false),
  selected = ref(''),
  frame = ref('')
const points = createSpatialDirectory((project, cursor, signal) =>
  archiveOnly.value
    ? archivePoints(project, cursor, signal)
    : spatialPoints(project, cursor, signal),
)
const canUseArchive = computed(() => {
  const error = points.state.error
  return (
    !archiveOnly.value &&
    error instanceof ApiFailure &&
    (error.status === 503 || error.kind === 'invalid-response')
  )
})
const observations = createCursorPager(
  (point, cursor, signal) => pointObservations(props.project, point, cursor, signal),
  (o) => o.id,
)
const items = points.items
watch(points.surveyId, () => {
  frame.value = ''
})
const groupKey = (p: SpatialPoint) =>
  p.position ? JSON.stringify([p.position.floor, p.position.frame]) : ''
const groups = computed(() => [
  ...new Map(
    items.value
      .filter((p) => p.position)
      .map((p) => [groupKey(p), p.position!.floor + ' · ' + p.position!.frame]),
  ).entries(),
])
const markers = computed(() => {
  const rows = items.value.filter(
    (p) => p.position && groupKey(p) === (frame.value || groups.value[0]?.[0]),
  )
  if (!rows.length) return []
  const xs = rows.map((p) => p.position!.x),
    ys = rows.map((p) => p.position!.y)
  const x0 = Math.min(...xs),
    x1 = Math.max(...xs),
    y0 = Math.min(...ys),
    y1 = Math.max(...ys)
  const span = Math.max(x1 - x0, y1 - y0, 1)
  return rows.map((p) => ({
    p,
    left: 50 + (80 * (p.position!.x - x0 - (x1 - x0) / 2)) / span,
    top: 50 - (80 * (p.position!.y - y0 - (y1 - y0) / 2)) / span,
  }))
})
const focus = computed(() => items.value.find((p) => p.id === selected.value))
function selectPoint(point: SpatialPoint) {
  if (point.position) frame.value = groupKey(point)
  selected.value = point.id
  observations.reset(point.id)
  void observations.next()
}
function selectFrame(value: string) {
  frame.value = value
  if (focus.value && groupKey(focus.value) !== value) {
    selected.value = ''
    observations.reset('')
  }
}
function loadDirectory(onlyArchive = false) {
  archiveOnly.value = onlyArchive
  points.reset(open.value ? props.project : '')
  selected.value = ''
  frame.value = ''
  observations.reset('')
  if (open.value) void points.next()
}
function toggle() {
  open.value = !open.value
  loadDirectory()
}
watch(
  () => props.project,
  () => {
    open.value = false
    loadDirectory()
  },
)
onMounted(() => {
  document.addEventListener('visibilitychange', points.checkExpiry)
  window.addEventListener('pageshow', points.checkExpiry)
  window.addEventListener('focus', points.checkExpiry)
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', points.checkExpiry)
  window.removeEventListener('pageshow', points.checkExpiry)
  window.removeEventListener('focus', points.checkExpiry)
  points.dispose()
  observations.dispose()
})
</script>
<template>
  <section class="ct-space" aria-label="点位空间视图">
    <button type="button" :aria-expanded="open" @click="toggle">
      {{ open ? '关闭点位空间视图' : '打开点位空间视图' }}
    </button>
    <template v-if="open">
      <h2>观察点位置</h2>
      <p v-if="points.state.error" role="alert">
        {{ failureFeedback(points.state.error).message }}
        <button @click="points.next()">重新读取位置</button>
        <button v-if="canUseArchive" type="button" @click="loadDirectory(true)">
          仅查看档案点位
        </button>
      </p>
      <p v-if="points.state.pending" role="status">正在读取点位…</p>
      <p v-else-if="points.state.status === 'empty'">当前项目尚无观察点。</p>
      <template v-if="groups.length">
        <label
          >楼层及坐标系
          <select
            :value="frame || groups[0]?.[0]"
            @change="selectFrame(($event.target as HTMLSelectElement).value)"
          >
            <option v-for="[key, label] in groups" :key="key" :value="key">{{ label }}</option>
          </select></label
        >
        <div class="ct-map" aria-label="相对位置图">
          <button
            v-for="marker in markers"
            :key="marker.p.id"
            type="button"
            :style="{ left: marker.left + '%', top: marker.top + '%' }"
            :aria-label="marker.p.name"
            :aria-pressed="selected === marker.p.id"
            :title="marker.p.name"
            @click="selectPoint(marker.p)"
          >
            {{ marker.p.code }}
          </button>
        </div>
      </template>
      <p v-else-if="archiveOnly && items.length">
        当前显示档案位置说明。关闭后重新打开空间视图可重试坐标读取。
      </p>
      <p v-else-if="items.length">当前点位没有可显示的坐标，可从列表查看位置说明。</p>
      <ul>
        <li v-for="p in items" :key="p.id">
          <button type="button" :aria-pressed="selected === p.id" @click="selectPoint(p)">
            {{ p.code }} · {{ p.name }}
          </button>
          {{ p.description || '位置未登记' }}
        </li>
      </ul>
      <button
        v-if="points.state.data?.next_cursor"
        :disabled="points.state.pending"
        @click="points.next()"
      >
        更多点位
      </button>
      <article v-if="focus">
        <h3>{{ focus.name }}</h3>
        <p v-if="focus.position">
          {{ focus.position.floor }} · {{ focus.position.frame }} · X {{ focus.position.x }} m，Y
          {{ focus.position.y }} m · 误差 {{ focus.position.uncertainty }} m ·
          {{ focus.position.source }}
        </p>
        <p v-else-if="archiveOnly">档案列表模式下仅显示位置说明。</p>
        <p v-else>此点位尚未登记坐标。</p>
        <RouterLink
          :to="{ name: 'asset-detail', params: { projectId: project, assetId: focus.id } }"
          >点位档案</RouterLink
        >
        <RouterLink
          v-if="focus.component"
          :to="{
            name: 'component-conditions',
            params: { projectId: project, componentId: focus.component },
          }"
          >所属构件的病害事项</RouterLink
        >
        <p v-if="observations.state.pending" role="status">正在读取观察…</p>
        <p v-if="observations.state.error" role="alert">
          {{ failureFeedback(observations.state.error).message }}
        </p>
        <p v-if="observations.state.status === 'empty'">没有可读取的观察。</p>
        <ul>
          <li v-for="obs in observations.state.data?.items" :key="obs.id">
            {{ obs.code }} · v{{ obs.version }} · {{ obs.description }}
            <RouterLink
              :to="{
                name: 'inspection-detail',
                params: { projectId: project, inspectionId: obs.execution },
              }"
              >查看巡检任务</RouterLink
            >
          </li>
        </ul>
        <button
          v-if="observations.state.data?.next_cursor"
          :disabled="observations.state.pending"
          @click="observations.next()"
        >
          更多观察
        </button>
      </article>
    </template>
  </section>
</template>
<style scoped>
.ct-space {
  margin: 1rem 0;
}
.ct-space article {
  padding: 1rem;
  background: var(--ct-surface);
}
.ct-space li {
  margin: 0.45rem 0;
}
.ct-space a {
  margin-inline-end: 1rem;
}
.ct-space button[aria-pressed='true'] {
  outline: 2px solid var(--ct-brand);
  font-weight: bold;
}
.ct-map {
  position: relative;
  width: min(100%, 32rem);
  aspect-ratio: 1;
  background: var(--ct-background);
  border: 1px solid var(--ct-border);
  overflow: hidden;
  margin-block: 0.8rem;
}
.ct-map button {
  position: absolute;
  transform: translate(-50%, -50%);
  max-width: 20%;
  overflow: hidden;
  text-overflow: ellipsis;
}
</style>
