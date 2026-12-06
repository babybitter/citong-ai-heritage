<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { ArrowLeft, GitBranch, History, Search } from '@lucide/vue'
import { workspace } from '../state/workspace.ts'
import { assetApi } from '../services/assets.ts'
import {
  conditionApi,
  eventLabels,
  trackingLabels,
  trackingStates,
} from '../services/conditions.ts'
import type { Condition } from '../services/conditions.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
import { readEvidencePreview } from '../services/evidence-preview.ts'
import { archiveScopeKey } from '../domain/archive.ts'
import type { ArchiveScope } from '../domain/archive.ts'
import { createCursorPager } from '../domain/async-resource.ts'
import { createConditionController, observationKey, timeText } from '../domain/conditions.ts'
import type { SourceRecord } from '../domain/conditions.ts'
import { createConditionPreviews } from '../domain/condition-preview.ts'
import CapabilityState from '../components/shared/CapabilityState.vue'
import StatusTag from '../components/shared/StatusTag.vue'
import ObservationPanel from '../components/conditions/ObservationPanel.vue'

const route = useRoute(),
  router = useRouter()
const scope = computed<ArchiveScope | null>(() => {
  const state = workspace.state
  return !state.revalidating &&
    state.sessionState === 'authenticated' &&
    state.context === 'ready' &&
    state.account &&
    state.capabilities
    ? {
        accountId: state.account.id,
        actorId: state.account.actor_subject_id,
        projectId: state.capabilities.project.id,
        authorizationVersion: state.capabilities.authorization_version,
      }
    : null
})
const scopeKey = computed(() => (scope.value ? archiveScopeKey(scope.value) : ''))
const components = createCursorPager(
  (project, cursor, signal) => assetApi.list(project, { kind: 'component', cursor }, signal),
  (row) => row.asset_id,
)
const previews = createConditionPreviews()
function restricted(error: ApiFailure) {
  previews.clear()
  components.reset('')
  if (error.status === 401) {
    workspace.invalidateSession()
    void router.replace({
      name: 'login',
      query: {
        returnToKey: 'issues',
        projectId: String(route.params.projectId),
        ...(typeof route.params.conditionId === 'string'
          ? { conditionId: route.params.conditionId }
          : {}),
        ...(typeof route.params.componentId === 'string'
          ? { componentId: route.params.componentId }
          : {}),
        ...(typeof route.params.version === 'string' ? { version: route.params.version } : {}),
      },
    })
  }
}
const controller = createConditionController(conditionApi, assetApi, restricted)
const data = computed(() => controller.state.data)
const condition = computed(() => data.value?.condition)
const selectedComponent = ref(''),
  stateFilter = ref('all'),
  search = ref('')
const firstComparison = ref(''),
  secondComparison = ref('')
const locked = computed(
  () => workspace.state.revalidating || controller.state.pending || !scope.value,
)
const feedback = computed(() =>
  controller.state.error ? failureFeedback(controller.state.error) : null,
)
const componentFeedback = computed(() =>
  components.state.error ? failureFeedback(components.state.error) : null,
)
const visible = computed(
  () =>
    data.value?.page?.items.filter(
      (row) =>
        (stateFilter.value === 'all' || row.tracking_state === stateFilter.value) &&
        (!search.value.trim() ||
          `${row.code} ${row.title}`.toLowerCase().includes(search.value.trim().toLowerCase())),
    ) ?? [],
)
const events = computed(() => data.value?.history?.items ?? [])
const comparisonSources = computed(() =>
  [
    ...new Map(
      (data.value?.comparisonSources ?? [])
        .filter((source) => source.observation)
        .map((source) => [observationKey(source), source]),
    ).values(),
  ].sort((a, b) => {
    const first = a.observation?.observed_at,
      second = b.observation?.observed_at
    return (
      (first ? Date.parse(first) : Number.MAX_SAFE_INTEGER) -
      (second ? Date.parse(second) : Number.MAX_SAFE_INTEGER)
    )
  }),
)
const compared = computed(() =>
  [firstComparison.value, secondComparison.value].map((key) =>
    comparisonSources.value.find((source) => observationKey(source) === key),
  ),
)
watch(comparisonSources, (sources) => {
  if (!sources.some((source) => observationKey(source) === firstComparison.value))
    firstComparison.value = sources[0] ? observationKey(sources[0]) : ''
  if (!sources.some((source) => observationKey(source) === secondComparison.value))
    secondComparison.value = sources[1] ? observationKey(sources[1]) : ''
})
function param(key: string) {
  return typeof route.params[key] === 'string' ? (route.params[key] as string) : undefined
}
watch(
  () => [scopeKey.value, param('componentId'), param('conditionId'), param('version')],
  () => {
    previews.clear(scopeKey.value)
    components.reset('')
    controller.clear()
    firstComparison.value = secondComparison.value = ''
    stateFilter.value = 'all'
    search.value = ''
    const current = scope.value
    if (!current) return
    if (!workspace.state.capabilities?.navigation_keys.includes('issues')) {
      controller.state.status = 'denied'
      return
    }
    selectedComponent.value = param('componentId') ?? ''
    components.reset(current.projectId)
    void loadComponents()
    if (param('componentId') || param('conditionId'))
      void controller.open(current, param('componentId'), param('conditionId'), param('version'))
  },
  { immediate: true, flush: 'sync' },
)
watch(
  () => workspace.state.revalidating,
  (pending) => {
    if (pending) previews.clear()
    else previews.clear(scopeKey.value)
  },
  { flush: 'sync' },
)
async function loadComponents() {
  const key = scopeKey.value
  await components.next()
  if (key !== scopeKey.value) return
  if (
    components.state.error instanceof ApiFailure &&
    [401, 403, 404].includes(components.state.error.status)
  )
    controller.handleFailure(components.state.error)
}
function destination(id: string, version?: string) {
  return {
    name: version ? 'condition-version' : 'condition-detail',
    params: {
      projectId: scope.value?.projectId ?? String(route.params.projectId),
      conditionId: id,
      ...(version ? { version } : {}),
    },
  }
}
async function chooseComponent() {
  if (!scope.value) return
  await router.push({
    name: selectedComponent.value ? 'component-conditions' : 'project-conditions',
    params: {
      projectId: scope.value.projectId,
      ...(selectedComponent.value ? { componentId: selectedComponent.value } : {}),
    },
  })
}
async function refresh() {
  previews.clear(scopeKey.value)
  await controller.refresh()
}
async function inspectEvent(id: string) {
  previews.clear(scopeKey.value)
  await controller.inspectEvent(id, [firstComparison.value, secondComparison.value])
}
async function preview(source: SourceRecord, index: number) {
  const file = source.observation?.files[index],
    current = scope.value,
    csrf = workspace.state.csrf
  if (!file || !current || !csrf || locked.value) return
  await previews.load(
    scopeKey.value,
    `${file.file_id}:${file.capture_id}`,
    (signal) => readEvidencePreview(current.projectId, file, csrf, signal),
    (error) => controller.handleFailure(error),
  )
}
const tone = (state: Condition['tracking_state']) =>
  state === 'tracking' ? 'information' : state === 'draft' ? 'pending' : 'neutral'
onBeforeUnmount(() => {
  previews.clear()
  controller.dispose()
  components.dispose()
})
</script>

<template>
  <section class="conditions-view">
    <header class="page-heading">
      <div>
        <p class="eyebrow"><GitBranch :size="16" aria-hidden="true" /> 长期跟踪</p>
        <h1>病害事项中心</h1>
        <p>围绕同一构件查阅观察、证据与关系沿革。</p>
      </div>
      <button v-if="data" type="button" :disabled="locked" @click="refresh">重新读取</button>
    </header>
    <div class="scope-notice">
      事项的技术跟踪状态与专业判断分别记录；没有记录或影像差异不代表安全结论。
    </div>
    <CapabilityState
      v-if="controller.state.status !== 'ready' && controller.state.status !== 'empty'"
      :state="controller.state.status"
      :message="feedback?.message"
      :request-id="feedback?.requestId"
      :pending="controller.state.pending"
      :retryable="['failed', 'stale'].includes(controller.state.status)"
      @retry="refresh"
    />
    <template v-if="!param('conditionId')">
      <section v-if="scope && controller.state.status !== 'denied'" class="filter-panel">
        <label for="condition-component">构件范围</label>
        <select
          id="condition-component"
          v-model="selectedComponent"
          :disabled="workspace.state.revalidating || controller.state.pending"
          @change="chooseComponent"
        >
          <option value="">请选择构件</option>
          <option
            v-for="item in components.state.data?.items"
            :key="item.asset_id"
            :value="item.asset_id"
          >
            {{ item.code }} · {{ item.name }}
          </option>
          <option
            v-if="
              data?.component &&
              !components.state.data?.items.some(
                (item) => item.asset_id === data!.component.asset_id,
              )
            "
            :value="data.component.asset_id"
          >
            {{ data.component.code }} · {{ data.component.name }}
          </option>
        </select>
        <button
          v-if="components.state.data?.next_cursor"
          type="button"
          :disabled="components.state.pending"
          @click="loadComponents"
        >
          继续载入构件
        </button>
        <p v-if="componentFeedback" role="alert">
          {{ componentFeedback.message }}
          <button type="button" :disabled="components.state.pending" @click="loadComponents">
            重试构件列表
          </button>
        </p>
        <p v-else-if="components.state.status === 'loading'" role="status">正在读取构件…</p>
        <p v-else-if="components.state.status === 'empty'">当前范围没有可列出的构件。</p>
      </section>
      <section v-if="data?.page" class="list-panel">
        <div class="section-title">
          <h2>{{ data.component.name }}</h2>
          <RouterLink
            :to="{
              name: 'asset-detail',
              params: { projectId: scope?.projectId, assetId: data.component.asset_id },
            }"
            >查看构件档案</RouterLink
          >
        </div>
        <div class="list-filters">
          <label
            >技术状态<select v-model="stateFilter">
              <option value="all">全部已载入状态</option>
              <option v-for="state in trackingStates" :key="state" :value="state">
                {{ trackingLabels[state] }}
              </option>
            </select></label
          >
          <label
            ><span><Search :size="14" aria-hidden="true" /> 编号或标题</span
            ><input v-model="search" type="search" maxlength="200" placeholder="筛选已载入事项"
          /></label>
        </div>
        <p class="meta">
          已载入 {{ data.page.items.length }} 项，当前筛选显示 {{ visible.length }} 项。{{
            data.page.next_cursor ? '还有记录可继续载入。' : '当前构件记录已载入。'
          }}
        </p>
        <CapabilityState
          v-if="!visible.length"
          state="empty"
          message="当前筛选没有事项记录；这不代表构件没有病害。"
        />
        <ul v-else class="condition-list">
          <li v-for="item in visible" :key="item.id">
            <RouterLink :to="destination(item.id)"
              ><span class="stable-code">{{ item.code }}</span
              ><strong>{{ item.title }}</strong
              ><span class="meta">v{{ item.version }}</span></RouterLink
            ><StatusTag
              :tone="tone(item.tracking_state)"
              :label="trackingLabels[item.tracking_state]"
            />
          </li>
        </ul>
        <button
          v-if="data.page.next_cursor"
          type="button"
          :disabled="locked"
          @click="controller.more('list')"
        >
          继续载入事项
        </button>
      </section>
    </template>
    <template v-if="condition && data">
      <nav class="back-links" aria-label="事项上下文">
        <RouterLink
          :to="{
            name: 'component-conditions',
            params: { projectId: scope?.projectId, componentId: condition.component_id },
          }"
          ><ArrowLeft :size="15" aria-hidden="true" /> 返回该构件事项</RouterLink
        ><RouterLink
          :to="{
            name: 'asset-version',
            params: {
              projectId: scope?.projectId,
              assetId: condition.component_id,
              version: condition.component_version,
            },
          }"
          >构件档案 v{{ condition.component_version }}</RouterLink
        >
      </nav>
      <section class="condition-heading">
        <p class="stable-code">
          {{ condition.code }} <span class="meta">· v{{ condition.version }}</span>
        </p>
        <h2>{{ condition.title }}</h2>
        <div class="section-title">
          <p>构件：{{ data.component.code }} · {{ data.component.name }}</p>
          <StatusTag
            :tone="tone(condition.tracking_state)"
            :label="trackingLabels[condition.tracking_state]"
          />
        </div>
        <p v-if="data.historical" class="scope-notice">
          正在读取精确历史版本。其状态与本次事件来源保留原值，后续沿革在下方单独列出。<RouterLink
            :to="destination(condition.condition_id)"
            >查看当前版本 v{{ data.current?.version }}</RouterLink
          >
        </p>
        <p v-if="condition.tracking_state === 'superseded'" class="scope-notice">
          旧编号仍保留。请从合并/拆分沿革查看后继事项；已有后继不表示病害消除。
        </p>
        <p class="meta">
          本版记录于 {{ timeText(condition.created_at) }} · 专业意见按下方精确观察版本分别读取。
        </p>
      </section>
      <section class="timeline-section">
        <div class="section-title">
          <h2><History :size="20" aria-hidden="true" /> 关系沿革</h2>
          <RouterLink
            v-if="workspace.state.capabilities?.navigation_keys.includes('followups')"
            :to="{
              name: 'condition-followups',
              params: { projectId: condition.project_id, conditionId: condition.condition_id },
            }"
            >查看该事项的复查记录</RouterLink
          >
          <span class="meta">最新记录在前 · 已载入 {{ events.length }} 条</span>
        </div>
        <ol class="timeline">
          <li
            v-for="event in events"
            :key="event.id"
            :class="{ selected: data.selectedEvent?.event.id === event.id }"
          >
            <time>{{ timeText(event.created_at) }}</time>
            <div>
              <strong>{{ eventLabels[event.event_kind] }}</strong>
              <p>{{ event.reason }}</p>
              <p class="meta identifier">操作账号 {{ event.author_account_id }}</p>
              <button
                type="button"
                :disabled="locked"
                :aria-pressed="data.selectedEvent?.event.id === event.id"
                @click="inspectEvent(event.id)"
              >
                查看关系与当次来源
              </button>
            </div>
          </li>
        </ol>
        <button
          v-if="data.history?.next_cursor"
          type="button"
          :disabled="locked"
          @click="controller.more('events')"
        >
          继续载入沿革
        </button>
        <section v-if="data.selectedEvent" class="event-detail">
          <h3>{{ eventLabels[data.selectedEvent.event.event_kind] }} · 变更明细</h3>
          <p>{{ data.selectedEvent.event.reason }}</p>
          <ul>
            <li
              v-for="participant in data.selectedEvent.participants"
              :key="participant.condition_id + participant.participant_role"
            >
              {{ participant.participant_role === 'source' ? '来源事项' : '后继事项' }}：<RouterLink
                :to="destination(participant.condition_id, participant.after_version)"
                >{{ participant.condition_id }} / v{{ participant.after_version }}</RouterLink
              ><span v-if="participant.before_version"
                >（变更前
                <RouterLink :to="destination(participant.condition_id, participant.before_version)"
                  >v{{ participant.before_version }}</RouterLink
                >）</span
              >
            </li>
          </ul>
          <p
            v-for="change in data.selectedEvent.association_changes"
            :key="change.link_id + ':' + change.version"
            class="meta"
          >
            {{ change.relation_state === 'active' ? '建立/保留关联' : '解除关联' }} ·
            {{ change.scope_basis }} · 关系 v{{ change.version }}
          </p>
          <details v-if="data.selectedEvent.authority">
            <summary>关系决定消费记录</summary>
            <p>{{ data.selectedEvent.authority.authority_reason }}</p>
            <p class="meta">
              范围：{{ data.selectedEvent.authority.professional_scope }} · 来源：{{
                data.selectedEvent.authority.source_reference
              }}
            </p>
            <p class="meta identifier">
              决定 {{ data.selectedEvent.authority.decision_id }} / v{{
                data.selectedEvent.authority.decision_version
              }}
              · 专家账号 {{ data.selectedEvent.authority.expert_account_id }}
            </p>
            <p class="meta">
              这是该次关系操作的历史消费记录，不能替代新操作的当前授权，也不表示已有观察诊断意见。
            </p>
          </details>
        </section>
      </section>
      <section class="sources-section">
        <div class="section-title">
          <h2>{{ data.selectedEvent ? '所选事件涉及的观察' : '当前关联的观察' }}</h2>
          <button
            v-if="data.selectedEvent && !data.historical"
            type="button"
            :disabled="locked"
            @click="refresh"
          >
            返回当前关联
          </button>
        </div>
        <p class="meta">
          {{
            data.selectedEvent
              ? '以下是该次事件的关系变化来源，不是该历史时刻全部有效关系的快照。'
              : '以下读取当前关联及其绑定的精确观察版本。'
          }}
          原图按当前权限申请，预览过期后需重新读取。
        </p>
        <CapabilityState
          v-if="!data.sources.length"
          state="empty"
          message="所选范围没有可展示的观察关联。可选择其他沿革事件查看历史来源。"
        />
        <div class="source-grid">
          <ObservationPanel
            v-for="source in data.sources"
            :key="source.link.link_id + ':' + source.link.version"
            :source="source"
            :previews="previews.state"
            :disabled="locked"
            :project-id="scope?.projectId ?? ''"
            :scope-key="scopeKey"
            @preview="preview"
            @restricted="controller.handleFailure"
          />
        </div>
      </section>
      <section class="compare-section">
        <h2>跨日期证据对照</h2>
        <p class="meta">
          从已载入的当前关联或沿革来源中选择两个精确观察版本。影像差异仅供人工对照，不自动推算增长率。
        </p>
        <div class="comparison-controls">
          <label v-for="(_, index) in [0, 1]" :key="index"
            >{{ index === 0 ? '左侧观察' : '右侧观察'
            }}<select
              :value="index === 0 ? firstComparison : secondComparison"
              :disabled="locked"
              @change="
                index === 0
                  ? (firstComparison = ($event.target as HTMLSelectElement).value)
                  : (secondComparison = ($event.target as HTMLSelectElement).value)
              "
            >
              <option value="">请选择观察版本</option>
              <option
                v-for="source in comparisonSources"
                :key="observationKey(source)"
                :value="observationKey(source)"
              >
                {{ timeText(source.observation!.observed_at, source.observation!.time_certainty) }}
                · {{ source.observation!.code }} v{{ source.candidate.observation_version }}
              </option>
            </select></label
          >
        </div>
        <p v-if="comparisonSources.length < 2" class="meta">
          当前可对照来源不足两条；可从上方历史事件载入更多来源。
        </p>
        <p v-if="firstComparison && firstComparison === secondComparison" role="status">
          两侧是同一观察版本，请选择不同版本或日期进行对照。
        </p>
        <div class="comparison-grid">
          <div v-for="(source, index) in compared" :key="index">
            <ObservationPanel
              v-if="source"
              :source="source"
              :previews="previews.state"
              :disabled="locked"
              :project-id="scope?.projectId ?? ''"
              :scope-key="scopeKey"
              @preview="preview"
              @restricted="controller.handleFailure"
            />
            <p v-else class="empty-side">尚未选择{{ index === 0 ? '左侧' : '右侧' }}观察</p>
          </div>
        </div>
      </section>
    </template>
  </section>
</template>

<style scoped>
.conditions-view {
  max-width: 1360px;
  margin: 0 auto;
  display: grid;
  gap: 22px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.page-heading,
.section-title,
.back-links {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.page-heading p,
h1,
h2,
h3 {
  margin: 0;
}
.page-heading p {
  color: var(--ct-muted);
}
.eyebrow {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}
h2 {
  font-size: 20px;
}
h2 svg {
  vertical-align: -3px;
}
h3 {
  font-size: 17px;
}
.scope-notice {
  border-left: 3px solid var(--ct-brand);
  background: var(--ct-surface);
  padding: 12px 16px;
  font-size: 14px;
}
.filter-panel,
.list-panel,
.condition-heading,
.timeline-section,
.compare-section {
  padding: 24px;
  border: 1px solid var(--ct-border);
  border-radius: 14px;
  background: var(--ct-surface);
  min-width: 0;
}
.filter-panel {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
select,
input {
  border: 1px solid var(--ct-border);
  border-radius: 8px;
  background: var(--ct-surface);
  color: var(--ct-text);
  padding: 8px 12px;
  max-width: 100%;
  min-width: 0;
}
.filter-panel select {
  flex: 1;
  min-width: min(100%, 240px);
}
.list-filters,
.comparison-controls {
  display: flex;
  gap: 16px;
  margin: 20px 0 12px;
  flex-wrap: wrap;
}
.list-filters label,
.comparison-controls label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  flex: 1;
  min-width: min(100%, 220px);
}
.condition-list {
  list-style: none;
  padding: 0;
  margin: 12px 0 20px;
}
.condition-list li {
  border-top: 1px solid var(--ct-border);
  padding: 18px 0;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
}
.condition-list a {
  display: flex;
  align-items: baseline;
  gap: 12px;
  flex-wrap: wrap;
}
.stable-code {
  color: var(--ct-brand);
  font-weight: 600;
  letter-spacing: 0.02em;
}
.meta {
  font-size: 13px;
  color: var(--ct-muted);
}
.identifier {
  font-family: ui-monospace, monospace;
  font-size: 12px;
  overflow-wrap: anywhere;
}
.back-links {
  justify-content: flex-start;
}
.back-links a {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  min-height: 44px;
}
.timeline {
  list-style: none;
  padding: 0;
  margin: 20px 0;
}
.timeline li {
  display: grid;
  grid-template-columns: 180px minmax(0, 1fr);
  gap: 18px;
  border-left: 2px solid var(--ct-border);
  padding: 16px 18px;
}
.timeline li.selected {
  border-color: var(--ct-brand);
  background: var(--ct-background);
}
.timeline time {
  color: var(--ct-muted);
  font-size: 13px;
}
.timeline p {
  margin: 6px 0;
  white-space: pre-wrap;
}
.event-detail {
  border-top: 1px solid var(--ct-border);
  margin-top: 16px;
  padding-top: 18px;
}
.event-detail li {
  margin: 8px 0;
}
summary {
  cursor: pointer;
  min-height: 44px;
  padding: 8px 0;
}
.source-grid,
.comparison-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.sources-section > .section-title {
  margin-bottom: 8px;
}
.comparison-grid > div {
  min-width: 0;
}
.empty-side {
  padding: 32px;
  border: 1px dashed var(--ct-border);
  border-radius: 12px;
  color: var(--ct-muted);
}
@media (max-width: 720px) {
  .filter-panel,
  .list-panel,
  .condition-heading,
  .timeline-section,
  .compare-section {
    padding: 16px;
  }
  .source-grid,
  .comparison-grid {
    grid-template-columns: 1fr;
  }
  .timeline li {
    grid-template-columns: 1fr;
    gap: 6px;
    padding: 12px;
  }
  .condition-list li {
    align-items: flex-start;
    flex-direction: column;
    gap: 6px;
  }
}
</style>
