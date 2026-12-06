<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { registerNavigationGuard } from '../domain/navigation-guard.ts'
import {
  Building2,
  ChevronRight,
  MapPin,
  Plus,
  History,
  FolderTree,
  ArrowLeft,
  FileText,
} from '@lucide/vue'
import { workspace } from '../state/workspace.ts'
import { assetApi, kindLabels, statusLabels, allowedChildren } from '../services/assets.ts'
import type {
  Asset,
  AssetCommand,
  AssetImport,
  CreateAsset,
  ReviseAsset,
  ImportAssets,
} from '../services/assets.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
import { createArchiveController, archiveScopeKey } from '../domain/archive.ts'
import type { ArchiveScope } from '../domain/archive.ts'
import { createSubmitController } from '../domain/submit-intent.ts'
import { createAssetPayload, reviseAssetPayload } from '../domain/archive-forms.ts'
import type { AssetForm } from '../domain/archive-forms.ts'
import CapabilityState from '../components/shared/CapabilityState.vue'
import StatusTag from '../components/shared/StatusTag.vue'
import AssetEditor from '../components/assets/AssetEditor.vue'
import AssetImportForm from '../components/assets/AssetImportForm.vue'
import SpatialDirectory from '../components/assets/SpatialDirectory.vue'
import { extensions } from '../domain/optional-extensions.ts'
import ArchiveSpatialReference from '../components/assets/ArchiveSpatialReference.vue'

const route = useRoute()
const router = useRouter()
const scope = computed<ArchiveScope | null>(() => {
  const state = workspace.state
  if (
    state.sessionState !== 'authenticated' ||
    state.context !== 'ready' ||
    !state.account ||
    !state.capabilities
  )
    return null
  return {
    accountId: state.account.id,
    actorId: state.account.actor_subject_id,
    projectId: state.capabilities.project.id,
    authorizationVersion: state.capabilities.authorization_version,
  }
})
const scopeKey = computed(() => (scope.value ? archiveScopeKey(scope.value) : ''))
const controller = createArchiveController(assetApi, (error) => {
  clearEditor()
  if (error.status === 401) {
    workspace.invalidateSession()
    void router.replace({
      name: 'login',
      query: { returnToKey: 'assets', projectId: String(route.params.projectId) },
    })
  }
})
const data = computed(() => controller.state.data)
const selected = computed(() => data.value?.selected ?? null)
const submission = shallowRef(createSubmitController<AssetCommand | AssetImport>(undefined, 262144))
const submitState = computed(() => submission.value.state)
const locked = computed(() =>
  ['uncertain', 'conflict', 'submitting'].includes(submitState.value.status),
)
const canWrite = computed(
  () =>
    !!data.value?.canMaintain &&
    !data.value.historical &&
    ['ready', 'empty'].includes(controller.state.status) &&
    !controller.state.pending &&
    !workspace.state.revalidating &&
    !locked.value,
)
const canCreateBelow = computed(
  () =>
    !selected.value ||
    (allowedChildren[selected.value.kind].length > 0 &&
      !['inactive', 'archived'].includes(selected.value.status)),
)
const panel = ref<'create' | 'edit' | 'import' | null>(null)
const panelKey = ref(0)
const formAsset = shallowRef<Asset | null>(null)
const formParent = shallowRef<Asset | null>(null)
const initialStatus = ref<'inactive' | undefined>()
const editorPending = ref(false)
const notice = ref('')
const error = shallowRef<unknown>(null)
const tab = ref<'detail' | 'history'>('detail')
const editorHeading = ref<HTMLElement>()
let editorRequest: AbortController | null = null
type Write =
  | { kind: 'create'; input: CreateAsset }
  | { kind: 'edit'; target: string; input: ReviseAsset }
  | { kind: 'import'; input: ImportAssets }
let pendingWrite: Write | null = null
const feedback = computed(() => (error.value ? failureFeedback(error.value) : null))
const resourceFeedback = computed(() =>
  controller.state.error ? failureFeedback(controller.state.error) : null,
)
const serverFields = computed(() => (error.value instanceof ApiFailure ? error.value.fields : []))
const imported = computed(() =>
  submitState.value.result && 'rows' in submitState.value.result ? submitState.value.result : null,
)
const statusTone = (status: Asset['status']) =>
  status === 'draft' ? 'pending' : status === 'active' ? 'information' : 'neutral'
function clearEditor() {
  editorRequest?.abort()
  editorRequest = null
  submission.value.dispose()
  submission.value = createSubmitController<AssetCommand | AssetImport>(undefined, 262144)
  panel.value = null
  pendingWrite = null
  formAsset.value = null
  formParent.value = null
  editorPending.value = false
  error.value = null
}
watch(
  () => [scopeKey.value, route.params.assetId, route.params.version] as const,
  () => {
    clearEditor()
    tab.value = 'detail'
    notice.value = ''
    const current = scope.value
    if (!current) {
      controller.clear()
      return
    }
    if (!workspace.state.capabilities?.navigation_keys.includes('assets')) {
      controller.clear()
      controller.state.status = 'denied'
      return
    }
    void controller.open(
      current,
      typeof route.params.assetId === 'string' ? route.params.assetId : undefined,
      typeof route.params.version === 'string' ? route.params.version : undefined,
    )
  },
  { immediate: true, flush: 'sync' },
)
watch(
  () => data.value?.canMaintain,
  (allowed) => {
    if (allowed === false) clearEditor()
  },
)
function destination(assetId?: string, version?: string) {
  return {
    name: version ? 'asset-version' : assetId ? 'asset-detail' : 'project-assets',
    params: {
      projectId: scope.value?.projectId ?? String(route.params.projectId),
      ...(assetId ? { assetId } : {}),
      ...(version ? { version } : {}),
    },
  }
}
async function navigate(assetId?: string, version?: string) {
  await router.push(destination(assetId, version))
}
function guardNavigation() {
  if (!scope.value) return true
  if (locked.value) {
    notice.value = '本次提交尚待确认，请先重试确认或核对冲突，再离开当前档案。'
    return false
  }
  return !panel.value || window.confirm('当前填写尚未保存。确定离开并舍弃填写内容吗？')
}
const unregisterGuard = registerNavigationGuard(
  guardNavigation,
  () => !!panel.value || locked.value,
)
onBeforeUnmount(() => {
  unregisterGuard()
  clearEditor()
  controller.dispose()
})
async function showEditor(kind: 'create' | 'edit' | 'import', inactive = false) {
  if (!canWrite.value || (kind !== 'edit' && !canCreateBelow.value) || !scope.value) return
  clearEditor()
  notice.value = ''
  const current = scope.value
  const key = scopeKey.value
  const asset = selected.value
  const request = new AbortController()
  editorRequest = request
  editorPending.value = true
  try {
    const parent =
      kind === 'edit' && asset?.parent_id
        ? await assetApi.detail(current.projectId, asset.parent_id, undefined, request.signal)
        : kind === 'edit'
          ? null
          : asset
    if (key !== scopeKey.value || request.signal.aborted || !canWrite.value) return
    formParent.value = parent
    formAsset.value = kind === 'edit' ? asset : null
    initialStatus.value = inactive ? 'inactive' : undefined
    panelKey.value++
    panel.value = kind
    await Promise.resolve()
    editorHeading.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  } catch (failure) {
    error.value = failure
    controller.handleFailure(failure)
  } finally {
    if (key === scopeKey.value) editorPending.value = false
  }
}
async function send(write: Write, retry = false) {
  const current = scope.value
  if (!current || workspace.state.revalidating || (!retry && !canWrite.value)) return
  const own = scopeKey.value
  const submitter = submission.value
  error.value = null
  notice.value = ''
  try {
    if (!retry) {
      const size = new TextEncoder().encode(JSON.stringify(write.input)).length
      if (size > (write.kind === 'import' ? 262144 : 16384)) {
        notice.value = '填写内容较多，请精简说明或减少本批行数后再提交。'
        return
      }
      submitter.prepare(
        `${own}:${write.kind}:${write.kind === 'edit' ? write.target : 'collection'}`,
        write.input,
      )
      pendingWrite = write
    }
    const result = await submitter.submit((intent, signal) => {
      const input = JSON.parse(intent.body)
      const csrf = workspace.state.csrf
      return write.kind === 'create'
        ? assetApi.create(current.projectId, input, csrf, intent.key, signal)
        : write.kind === 'edit'
          ? assetApi.revise(current.projectId, write.target, input, csrf, intent.key, signal)
          : assetApi.import(current.projectId, input, csrf, intent.key, signal)
    })
    if (own !== scopeKey.value || submitter !== submission.value) return
    if ('rows' in result) {
      notice.value = '本批结果已确认，请查看每行的处理结果。'
      return
    }
    clearEditor()
    notice.value = '档案已保存，旧版本继续保留。'
    if (route.params.assetId === result.result.asset_id && !route.params.version)
      await controller.refresh()
    else await navigate(result.result.asset_id)
  } catch (failure) {
    if (own !== scopeKey.value || submitter !== submission.value) return
    error.value = failure
    controller.handleFailure(failure)
  }
}
function submitForm(form: AssetForm) {
  if (panel.value === 'edit' && formAsset.value)
    void send({
      kind: 'edit',
      target: formAsset.value.asset_id,
      input: reviseAssetPayload(form, formParent.value, formAsset.value.version),
    })
  else void send({ kind: 'create', input: createAssetPayload(form, formParent.value) })
}
async function reconcile() {
  if (
    !scope.value ||
    !pendingWrite ||
    submitState.value.status !== 'conflict' ||
    (error.value instanceof ApiFailure && error.value.code === 'ASSET_IDEMPOTENCY_CONFLICT')
  )
    return
  const current = scope.value
  const own = scopeKey.value
  const request = new AbortController()
  editorRequest?.abort()
  editorRequest = request
  editorPending.value = true
  try {
    const page = await assetApi.list(current.projectId, { kind: 'site' }, request.signal)
    if (!page.can_maintain) throw new ApiFailure(403)
    const fresh =
      pendingWrite.kind === 'edit'
        ? await assetApi.detail(current.projectId, pendingWrite.target, undefined, request.signal)
        : null
    const parent = fresh?.parent_id
      ? await assetApi.detail(current.projectId, fresh.parent_id, undefined, request.signal)
      : formParent.value
        ? await assetApi.detail(
            current.projectId,
            formParent.value.asset_id,
            undefined,
            request.signal,
          )
        : null
    if (own !== scopeKey.value || request.signal.aborted) return
    submission.value.resetAfterReconcile()
    pendingWrite = null
    if (fresh) {
      formAsset.value = fresh
      panelKey.value++
    }
    formParent.value = parent
    error.value = null
    notice.value = fresh
      ? '已读取最新版本，请重新填写并确认修改。'
      : '已核对当前目录，请更正编码或所属对象后重新提交。'
  } catch (failure) {
    if (own === scopeKey.value) {
      error.value = failure
      controller.handleFailure(failure)
    }
  } finally {
    if (own === scopeKey.value) editorPending.value = false
  }
}
async function closeEditor() {
  if (locked.value) {
    notice.value = '提交结果尚未确认，不能直接舍弃并生成另一笔提交。'
    return
  }
  clearEditor()
  await controller.refresh()
}
async function history() {
  tab.value = 'history'
  await controller.loadHistory()
}
</script>

<template>
  <div class="ct-archives">
    <header class="ct-archive-heading">
      <div>
        <p class="ct-archive-eyebrow">保护对象 · 可追溯记录</p>
        <h1>古建档案</h1>
        <p>从古建、建筑与构件定位到观察点，让每次巡检有明确的记录位置。</p>
      </div>
      <div v-if="data && !panel" class="ct-button-row">
        <button v-if="canWrite && canCreateBelow" type="button" @click="showEditor('import')">
          批量建档</button
        ><button
          v-if="canWrite && canCreateBelow"
          type="button"
          class="ct-primary-button"
          @click="showEditor('create')"
        >
          <Plus :size="18" aria-hidden="true" />{{ selected ? '新增下级' : '建立古建档案' }}
        </button>
      </div>
    </header>
    <p v-if="notice" class="ct-archive-notice" role="status">{{ notice }}</p>
    <CapabilityState
      v-if="!data"
      :state="controller.state.status"
      :message="resourceFeedback?.message"
      :request-id="resourceFeedback?.requestId"
      :retryable="!!scope"
      :pending="controller.state.pending"
      @retry="
        controller.open(
          scope!,
          typeof route.params.assetId === 'string' ? route.params.assetId : undefined,
          typeof route.params.version === 'string' ? route.params.version : undefined,
        )
      "
    />
    <template v-else>
      <SpatialDirectory
        v-if="extensions.spatial && scope && !selected && !panel && !workspace.state.revalidating"
        :key="scopeKey"
        :project="scope.projectId"
      />
      <div v-if="controller.state.status === 'stale'" class="ct-archive-warning" role="alert">
        {{ resourceFeedback?.message || '内容正在更新，请稍候再操作。' }}
        <button v-if="!controller.state.pending" type="button" @click="controller.refresh()">
          重新读取
        </button>
      </div>
      <div class="ct-archive-layout">
        <aside class="ct-archive-directory" aria-label="古建档案目录">
          <div class="ct-directory-title">
            <FolderTree :size="20" aria-hidden="true" />
            <h2>档案目录</h2>
          </div>
          <button
            type="button"
            class="ct-directory-root"
            :aria-current="!selected ? 'page' : undefined"
            @click="navigate()"
          >
            全部古建
          </button>
          <ul class="ct-directory-list">
            <li v-for="site in data.roots.items" :key="site.asset_id">
              <button
                type="button"
                :class="{
                  selected:
                    site.asset_id === selected?.asset_id ||
                    data.ancestors.some((item) => item.asset_id === site.asset_id),
                }"
                @click="navigate(site.asset_id)"
              >
                <Building2 :size="18" aria-hidden="true" /><span
                  >{{ site.name }}<small>{{ site.code }}</small></span
                >
              </button>
            </li>
          </ul>
          <p v-if="!data.roots.items.length" class="ct-directory-empty">本项目尚无古建档案。</p>
          <button
            v-if="data.roots.next_cursor"
            type="button"
            :disabled="controller.state.pending"
            @click="controller.more('roots')"
          >
            加载更多古建
          </button>
          <div v-if="selected" class="ct-directory-path">
            <p>当前路径</p>
            <ol>
              <li v-for="asset in [...data.ancestors, selected]" :key="asset.asset_id">
                <button
                  type="button"
                  :aria-current="asset.asset_id === selected.asset_id ? 'page' : undefined"
                  @click="navigate(asset.asset_id)"
                >
                  {{ kindLabels[asset.kind] }} · {{ asset.name }}
                </button>
              </li>
            </ol>
          </div>
        </aside>
        <main class="ct-archive-main">
          <nav class="ct-archive-breadcrumbs" aria-label="档案位置">
            <button type="button" @click="navigate()">全部古建</button
            ><template
              v-for="asset in [...data.ancestors, ...(selected ? [selected] : [])]"
              :key="asset.asset_id"
              ><ChevronRight :size="14" aria-hidden="true" /><button
                type="button"
                :aria-current="asset.asset_id === selected?.asset_id ? 'page' : undefined"
                @click="navigate(asset.asset_id)"
              >
                {{ asset.name }}
              </button></template
            >
          </nav>
          <section v-if="panel" ref="editorHeading" class="ct-archive-panel ct-editor-panel">
            <div v-if="feedback" class="ct-archive-error" role="alert">
              <p>{{ feedback.message }}</p>
              <p v-if="feedback.requestId" class="ct-meta">请求编号：{{ feedback.requestId }}</p>
            </div>
            <div v-if="submitState.status === 'uncertain'" class="ct-archive-warning">
              <p>结果尚未确认。请保留本次填写，重试将继续确认同一次提交。</p>
              <button
                type="button"
                :disabled="workspace.state.revalidating"
                @click="pendingWrite && send(pendingWrite, true)"
              >
                重试确认本次提交
              </button>
            </div>
            <div v-if="submitState.status === 'conflict'" class="ct-archive-warning">
              <p>请核对当前档案后，再确认新的修改。未确认前不会重复创建。</p>
              <button
                v-if="!(error instanceof ApiFailure && error.code === 'ASSET_IDEMPOTENCY_CONFLICT')"
                type="button"
                :disabled="editorPending"
                @click="reconcile"
              >
                读取最新内容并继续修改
              </button>
              <p v-else>请保留请求编号并联系项目管理员核对本次提交。</p>
            </div>
            <AssetImportForm
              v-if="panel === 'import'"
              :key="panelKey"
              :parent="formParent"
              :pending="submitState.status === 'submitting'"
              :locked="locked || workspace.state.revalidating || editorPending"
              :result="imported"
              @submit="send({ kind: 'import', input: $event })"
              @cancel="closeEditor"
            />
            <AssetEditor
              v-else
              :key="panelKey"
              :asset="formAsset"
              :parent="formParent"
              :initial-status="initialStatus"
              :pending="submitState.status === 'submitting'"
              :locked="locked || workspace.state.revalidating || editorPending"
              :server-fields="serverFields"
              :server-message="feedback?.message"
              @submit="submitForm"
              @cancel="closeEditor"
            />
          </section>
          <template v-else-if="selected">
            <section class="ct-archive-panel">
              <div class="ct-detail-title">
                <div class="ct-detail-symbol">
                  <MapPin
                    v-if="selected.kind === 'point'"
                    :size="28"
                    aria-hidden="true"
                  /><Building2 v-else :size="28" aria-hidden="true" />
                </div>
                <div class="ct-detail-title-body">
                  <p class="ct-meta">{{ kindLabels[selected.kind] }} · {{ selected.code }}</p>
                  <h2>{{ selected.name }}</h2>
                  <div class="ct-detail-tags">
                    <StatusTag
                      :label="statusLabels[selected.status]"
                      :tone="statusTone(selected.status)"
                    /><span>版本 {{ selected.version }}</span
                    ><span v-if="data.historical">历史快照 · 只读</span>
                  </div>
                </div>
                <div v-if="canWrite" class="ct-button-row">
                  <button type="button" :disabled="editorPending" @click="showEditor('edit')">
                    编辑档案</button
                  ><button
                    v-if="!['inactive', 'archived'].includes(selected.status)"
                    type="button"
                    :disabled="editorPending"
                    @click="showEditor('edit', true)"
                  >
                    停用
                  </button>
                </div>
              </div>
              <p v-if="data.historical" class="ct-archive-notice">
                正在查看已保存的历史版本。当前位置与复拍要求按当时记录展示。<button
                  type="button"
                  @click="navigate(selected.asset_id)"
                >
                  返回当前档案
                </button>
              </p>
              <p
                v-else-if="['inactive', 'archived'].includes(selected.status)"
                class="ct-archive-warning"
              >
                此档案已停用或归档，不能继续在其下新增对象。旧版本与原关联仍可查阅。
              </p>
              <p v-if="!data.canMaintain" class="ct-readonly">当前为只读访问，可查看获准内容。</p>
              <ArchiveSpatialReference
                v-if="
                  extensions.spatial && scope && tab === 'detail' && !workspace.state.revalidating
                "
                :key="scopeKey + selected.asset_id + selected.version"
                :project="scope.projectId"
                :asset="selected.asset_id"
                :version="selected.version"
              />
              <div class="ct-detail-tabs" role="tablist" aria-label="档案内容">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="tab === 'detail'"
                  @click="tab = 'detail'"
                >
                  <FileText :size="16" aria-hidden="true" />档案详情</button
                ><button
                  type="button"
                  role="tab"
                  :aria-selected="tab === 'history'"
                  @click="history"
                >
                  <History :size="16" aria-hidden="true" />历史记录
                </button>
              </div>
              <dl v-if="tab === 'detail'" class="ct-archive-facts">
                <div>
                  <dt>稳定编码</dt>
                  <dd>{{ selected.code }}</dd>
                </div>
                <div>
                  <dt>对象类型</dt>
                  <dd>{{ kindLabels[selected.kind] }}</dd>
                </div>
                <div class="ct-fact-wide">
                  <dt>位置说明</dt>
                  <dd>{{ selected.location_description || '尚未填写位置说明' }}</dd>
                </div>
                <div class="ct-fact-wide ct-recapture">
                  <dt>复拍要求</dt>
                  <dd>{{ selected.recapture_requirements || '尚未填写复拍要求' }}</dd>
                </div>
                <div>
                  <dt>位置核验</dt>
                  <dd>
                    {{
                      { unknown: '尚未核验', draft: '待核验', confirmed: '已记录确认' }[
                        selected.location_verification
                      ]
                    }}
                  </dd>
                </div>
                <div>
                  <dt>资料性质</dt>
                  <dd>
                    {{
                      {
                        user_provided: '提供的资料',
                        design_fixture: '设计样例',
                        field_verified: '现场核验资料',
                      }[selected.source_kind]
                    }}
                  </dd>
                </div>
                <div class="ct-fact-wide">
                  <dt>资料来源</dt>
                  <dd>{{ selected.source_reference }}</dd>
                </div>
                <div class="ct-fact-wide">
                  <dt>本版说明</dt>
                  <dd>{{ selected.reason }}</dd>
                </div>
                <div>
                  <dt>记录时间</dt>
                  <dd>{{ new Date(selected.changed_at).toLocaleString('zh-CN') }}</dd>
                </div>
              </dl>
              <div v-else class="ct-history">
                <CapabilityState
                  v-if="!controller.history.data"
                  :state="controller.history.status"
                  :pending="controller.history.pending"
                  :retryable="true"
                  @retry="controller.loadHistory()"
                />
                <ol v-else>
                  <li v-for="version in controller.history.data.items" :key="version.version">
                    <div>
                      <strong>版本 {{ version.version }} · {{ version.name }}</strong>
                      <p>{{ version.reason }}</p>
                      <small
                        >{{ new Date(version.changed_at).toLocaleString('zh-CN') }} ·
                        {{ statusLabels[version.status] }}</small
                      >
                    </div>
                    <button type="button" @click="navigate(version.asset_id, version.version)">
                      查看此版本
                    </button>
                  </li>
                </ol>
                <button
                  v-if="controller.history.data?.next_cursor"
                  type="button"
                  :disabled="controller.history.pending"
                  @click="controller.loadHistory(true)"
                >
                  加载更早记录
                </button>
              </div>
            </section>
            <section v-if="data.children" class="ct-archive-panel">
              <div class="ct-section-heading">
                <h2>下级档案</h2>
                <span class="ct-meta">{{ kindLabels[selected.kind] }}之下的建筑、构件与观察点</span>
              </div>
              <div v-if="data.children.items.length" class="ct-child-grid">
                <button
                  v-for="child in data.children.items"
                  :key="child.asset_id"
                  type="button"
                  class="ct-child-card"
                  @click="navigate(child.asset_id)"
                >
                  <span class="ct-child-kind">{{ kindLabels[child.kind] }}</span><strong>{{
                    child.name
                  }}</strong
                  ><small>{{ child.code }}</small
                  ><StatusTag
                    :label="statusLabels[child.status]"
                    :tone="statusTone(child.status)"
                  />
                </button>
              </div>
              <div v-else class="ct-archive-empty">
                <MapPin :size="32" aria-hidden="true" />
                <h3>尚未建立下级档案</h3>
                <p>
                  {{
                    canWrite && canCreateBelow
                      ? '可从当前对象继续建立构件或观察点，并填写定位与复拍要求。'
                      : '当前范围没有下级记录。'
                  }}
                </p>
                <button
                  v-if="canWrite && canCreateBelow"
                  type="button"
                  @click="showEditor('create')"
                >
                  建立下级档案
                </button>
              </div>
              <button
                v-if="data.children.next_cursor"
                type="button"
                :disabled="controller.state.pending"
                @click="controller.more('children')"
              >
                加载更多下级档案
              </button>
            </section>
            <button
              type="button"
              class="ct-return-button"
              @click="navigate(data.ancestors.at(-1)?.asset_id)"
            >
              <ArrowLeft :size="16" aria-hidden="true" />{{
                data.ancestors.length ? '返回所属对象' : '返回古建目录'
              }}
            </button>
          </template>
          <section v-else class="ct-archive-panel">
            <div class="ct-section-heading">
              <h2>项目古建</h2>
              <span v-if="!data.canMaintain" class="ct-readonly">只读访问</span>
            </div>
            <div v-if="data.roots.items.length" class="ct-child-grid">
              <button
                v-for="site in data.roots.items"
                :key="site.asset_id"
                type="button"
                class="ct-child-card"
                @click="navigate(site.asset_id)"
              >
                <span class="ct-child-kind">古建档案</span><strong>{{ site.name }}</strong
                ><small>{{ site.code }}</small
                ><StatusTag :label="statusLabels[site.status]" :tone="statusTone(site.status)" />
              </button>
            </div>
            <div v-else class="ct-archive-empty">
              <Building2 :size="40" aria-hidden="true" />
              <h2>为本项目建立第一份档案</h2>
              <p>从古建名称与稳定编码开始，逐步补充建筑、构件、观察点和复拍要求。</p>
              <button
                v-if="data.canMaintain && !workspace.state.revalidating"
                type="button"
                class="ct-primary-button"
                @click="showEditor('create')"
              >
                建立古建草稿
              </button>
              <p v-else>当前没有建档权限，请联系项目负责人安排。</p>
            </div>
          </section>
        </main>
      </div>
    </template>
  </div>
</template>

<style scoped>
.ct-archive-heading {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 20px;
  margin-bottom: 24px;
}
.ct-archive-heading h1 {
  margin: 4px 0 8px;
}
.ct-archive-heading p {
  margin: 0;
  color: var(--ct-muted);
  font-size: 14px;
}
.ct-archive-eyebrow {
  letter-spacing: 1px;
}
.ct-primary-button {
  gap: 8px;
}
.ct-archive-layout {
  display: grid;
  grid-template-columns: 260px minmax(0, 1fr);
  gap: 24px;
  align-items: start;
}
.ct-archive-directory,
.ct-archive-panel {
  padding: 24px;
  background: var(--ct-surface);
  border: 1px solid var(--ct-border);
  border-radius: 12px;
}
.ct-archive-directory {
  padding: 20px 12px;
  position: sticky;
  top: 20px;
}
.ct-directory-title {
  display: flex;
  gap: 10px;
  padding: 0 10px 16px;
  align-items: center;
  color: var(--ct-brand);
}
h2 {
  margin: 0;
  font-size: 19px;
}
.ct-directory-title h2 {
  font-size: 16px;
}
.ct-directory-list,
.ct-directory-path ol {
  list-style: none;
  padding: 0;
  margin: 0;
}
.ct-directory-list button,
.ct-directory-root {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  text-align: left;
  border: 0;
  width: 100%;
  padding: 12px;
  background: transparent;
}
.ct-directory-list button.selected {
  color: var(--ct-brand);
  background: var(--el-color-primary-light-9);
}
.ct-directory-list span {
  min-width: 0;
  overflow-wrap: anywhere;
}
.ct-directory-list svg {
  flex: none;
  margin-top: 4px;
}
.ct-directory-list small {
  display: block;
  font-size: 12px;
  color: var(--ct-muted);
  margin-top: 3px;
}
.ct-directory-empty {
  margin: 12px;
  color: var(--ct-muted);
  font-size: 14px;
}
.ct-directory-path {
  margin: 20px 10px 0;
  border-top: 1px solid var(--ct-border);
  padding-top: 12px;
}
.ct-directory-path p {
  color: var(--ct-muted);
  font-size: 12px;
}
.ct-directory-path li {
  border-left: 2px solid var(--ct-border);
  margin-left: 4px;
  padding-left: 10px;
}
.ct-directory-path button {
  border: 0;
  padding: 6px 4px;
  text-align: left;
  background: transparent;
  font-size: 13px;
}
.ct-directory-path [aria-current='page'] {
  color: var(--ct-brand);
  font-weight: 600;
}
.ct-archive-main {
  min-width: 0;
}
.ct-archive-panel {
  margin-bottom: 20px;
}
.ct-archive-breadcrumbs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px;
  margin: 0 0 12px;
}
.ct-archive-breadcrumbs button {
  font-size: 13px;
  border: 0;
  padding: 4px 6px;
  background: transparent;
  color: var(--ct-muted);
}
.ct-archive-breadcrumbs [aria-current='page'] {
  color: var(--ct-brand);
  font-weight: 600;
}
.ct-detail-title {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}
.ct-detail-symbol {
  padding: 14px;
  border-radius: 12px;
  color: var(--ct-brand);
  background: var(--el-color-primary-light-9);
  display: flex;
}
.ct-detail-title-body {
  flex: 1;
  min-width: 180px;
  overflow-wrap: anywhere;
}
.ct-detail-title h2 {
  font-size: 24px;
  margin: 4px 0 10px;
}
.ct-detail-tags {
  display: flex;
  gap: 12px;
  align-items: center;
  flex-wrap: wrap;
  font-size: 13px;
  color: var(--ct-muted);
}
.ct-meta {
  color: var(--ct-muted);
  font-size: 13px;
  margin: 0;
}
.ct-detail-tabs {
  display: flex;
  gap: 24px;
  border-bottom: 1px solid var(--ct-border);
  margin-top: 24px;
}
.ct-detail-tabs button {
  display: flex;
  gap: 7px;
  align-items: center;
  border: 0;
  border-bottom: 3px solid transparent;
  border-radius: 0;
  padding: 12px 0;
  color: var(--ct-muted);
  background: transparent;
}
.ct-detail-tabs [aria-selected='true'] {
  border-bottom-color: var(--ct-brand);
  color: var(--ct-brand);
  font-weight: 600;
}
.ct-archive-facts {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 22px;
  margin: 24px 0 4px;
}
.ct-archive-facts dt {
  color: var(--ct-muted);
  font-size: 13px;
  margin-bottom: 6px;
}
.ct-archive-facts dd {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.ct-fact-wide {
  grid-column: 1/-1;
}
.ct-recapture {
  padding: 16px;
  background: var(--ct-background);
  border-left: 3px solid var(--ct-accent);
  border-radius: 6px;
}
.ct-section-heading {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-bottom: 20px;
}
.ct-child-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
.ct-child-card {
  text-align: left;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  padding: 20px;
  border-color: var(--ct-border);
  min-width: 0;
  overflow-wrap: anywhere;
}
.ct-child-card strong {
  font-size: 17px;
}
.ct-child-card small {
  font-size: 13px;
  color: var(--ct-muted);
}
.ct-child-kind {
  font-size: 12px;
  color: var(--ct-brand);
}
.ct-archive-empty {
  text-align: center;
  padding: 36px 16px;
  color: var(--ct-muted);
}
.ct-archive-empty svg {
  color: var(--ct-brand);
  margin-bottom: 12px;
}
.ct-archive-empty h2,
.ct-archive-empty h3 {
  color: var(--ct-text);
  margin: 8px 0;
}
.ct-archive-empty p {
  max-width: 600px;
  margin: 12px auto 20px;
}
.ct-archive-notice,
.ct-archive-warning,
.ct-archive-error {
  padding: 14px 18px;
  border-radius: 8px;
  font-size: 14px;
  margin: 16px 0;
}
.ct-archive-notice {
  color: var(--ct-brand);
  background: var(--el-color-primary-light-9);
}
.ct-archive-warning {
  color: var(--ct-pending);
  background: #fff8e7;
  border: 1px solid #e6d7ae;
}
.ct-archive-error {
  color: var(--ct-error);
  background: #fef2f2;
  border: 1px solid #f0c6c6;
}
.ct-archive-notice button {
  margin-left: 12px;
}
.ct-archive-error p {
  margin: 4px 0;
}
.ct-readonly {
  color: var(--ct-muted);
  font-size: 13px;
}
.ct-return-button {
  display: flex;
  gap: 8px;
  align-items: center;
}
.ct-history ol {
  padding: 0;
  margin: 0;
  list-style: none;
}
.ct-history li {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 20px 0;
  border-bottom: 1px solid var(--ct-border);
}
.ct-history p {
  margin: 6px 0;
  overflow-wrap: anywhere;
}
.ct-history small {
  color: var(--ct-muted);
}
.ct-history li > div {
  min-width: 0;
}
@media (max-width: 1150px) {
  .ct-archive-layout {
    grid-template-columns: 220px minmax(0, 1fr);
    gap: 16px;
  }
  .ct-child-grid {
    grid-template-columns: 1fr;
  }
  .ct-archive-panel {
    padding: 20px;
  }
}
@media (max-width: 800px) {
  .ct-archive-layout {
    grid-template-columns: 1fr;
  }
  .ct-archive-directory {
    position: static;
  }
  .ct-directory-list {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .ct-directory-path {
    display: none;
  }
  .ct-archive-heading {
    flex-wrap: wrap;
  }
  .ct-archive-facts {
    grid-template-columns: 1fr;
  }
  .ct-history li {
    align-items: flex-start;
    flex-wrap: wrap;
  }
}
@media (max-width: 420px) {
  .ct-directory-list {
    grid-template-columns: 1fr;
  }
  .ct-archive-panel {
    padding: 16px;
  }
  .ct-detail-symbol {
    display: none;
  }
  .ct-detail-title h2 {
    font-size: 22px;
  }
}
</style>
