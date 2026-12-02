<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import CapabilityState from '../components/shared/CapabilityState.vue'
import StatusTag from '../components/shared/StatusTag.vue'
import RecordTable from '../components/shared/RecordTable.vue'
import FormField from '../components/shared/FormField.vue'
import FormActions from '../components/shared/FormActions.vue'
import CapturePanel, { type CaptureItem } from '../components/shared/CapturePanel.vue'
import WorkflowSteps from '../components/shared/WorkflowSteps.vue'
import { createCursorPager } from '../domain/async-resource.ts'
import { createSubmitController } from '../domain/submit-intent.ts'
import { createRunMonitor } from '../domain/run-monitor.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'

const A = '10000000-0000-0000-0000-000000000001'
const B = '10000000-0000-0000-0000-000000000002'
const note = ref('')
const fieldError = ref('')
const notice = ref('')
const resultNotice = ref<HTMLElement>()
const submit = createSubmitController<{ receipt: string }>()
let finishSubmit: ((value: { receipt: string }) => void) | null = null
async function releaseDemo() {
  notice.value = '正在接收演练结果…'
  await nextTick()
  resultNotice.value?.focus()
  finishSubmit?.({ receipt: 'SIM-only' })
  finishSubmit = null
}
function resetForm() {
  note.value = ''
  fieldError.value = ''
  submit.resetAfterReconcile()
}
async function save() {
  fieldError.value = ''
  if (!note.value.trim()) {
    fieldError.value = '请填写可观察到的现象；无法确认的部分请注明。'
    await nextTick()
    document.getElementById('observation-note')?.focus()
    return
  }
  try {
    submit.prepare(`${A}/lab-observation`, { note: note.value })
    await submit.submit(
      () =>
        new Promise((resolve) => {
          finishSubmit = resolve
        }),
    )
    notice.value = '演练适配器已返回。未保存到任何业务数据库。'
  } catch (error) {
    notice.value = failureFeedback(error).message
  }
}
const tableMode = ref<'ready' | 'empty' | 'failed' | 'denied'>('ready')
const pager = createCursorPager(
  async (_scope, cursor) => {
    if (tableMode.value === 'failed') throw new ApiFailure(503)
    if (tableMode.value === 'denied') throw new ApiFailure(403)
    return {
      items:
        tableMode.value === 'empty'
          ? []
          : cursor
            ? [{ id: B, name: 'SIM 观察点乙', material: '未知，待核实' }]
            : [
                {
                  id: A,
                  name: 'SIM 闽南红砖立面演练观察点・超长名称换行展示',
                  material: '红砖（演练输入）',
                },
              ],
      next_cursor: tableMode.value === 'ready' && !cursor ? 'opaque-lab-page-2' : null,
      evaluated_at: new Date().toISOString(),
    }
  },
  (row) => row.id,
)
function reloadTable() {
  pager.reset(`${A}/${tableMode.value}`)
  void pager.next()
}
const tableError = computed(() => (pager.state.error ? failureFeedback(pager.state.error) : null))
const columns = [
  { key: 'name', label: '观察点名称' },
  { key: 'id', label: '记录编号' },
  { key: 'material', label: '材料与来源' },
] as const
const files = ref<CaptureItem[]>([])
function selectFiles(selected: File[]) {
  files.value = selected.map((file) => ({
    id: crypto.randomUUID(),
    name: file.name,
    state: 'selected',
  }))
}
function showUploadFailure() {
  files.value = [
    {
      id: 'fixture',
      name: 'SIM 红砖立面观察.jpg',
      state: 'failed',
      retryable: true,
      message: '演练接收失败，文字记录仍保留。',
    },
  ]
}
function retryUpload(id: string) {
  files.value = files.value.map((file) =>
    file.id === id ? { ...file, state: 'uploading', progress: null } : file,
  )
}
function showQueuedUpload() {
  files.value = [{ id: 'fixture', name: 'SIM 红砖立面观察.jpg', state: 'queued' }]
}
function showUnconfirmedReceipt() {
  files.value = [{ id: 'fixture', name: 'SIM 红砖立面观察.jpg', state: 'received' }]
}
const runStatus = ref<
  | 'queued'
  | 'running'
  | 'delayed'
  | 'awaiting_human'
  | 'cancel_requested'
  | 'succeeded'
  | 'failed'
  | 'cancelled'
>('queued')
let runVersion = 0
let monitor = createRunMonitor({
  read: async () => ({
    project_id: A,
    run_id: B,
    version: String(++runVersion),
    status: runStatus.value,
    progress: null,
    evaluated_at: new Date().toISOString(),
  }),
})
monitor.select(A, B)
const monitorRef = ref(monitor)
async function restoreRun() {
  monitor.dispose()
  monitor = createRunMonitor({
    read: async () => ({
      project_id: A,
      run_id: B,
      version: String(++runVersion),
      status: runStatus.value,
      progress: null,
      evaluated_at: new Date().toISOString(),
    }),
  })
  monitor.select(A, B)
  monitorRef.value = monitor
  await monitor.refresh()
}
reloadTable()
</script>
<template>
  <main class="lab">
    <header class="lab-heading">
      <div>
        <p class="lab-eyebrow">刺桐智护 / 设计与交互验收</p>
        <h1>通用组件工作台</h1>
        <p>
          SIM 工程演练 ·
          本页仅开发环境可用，所有适配器均为受控演练，无真实采集、上传、签认或后台任务。
        </p>
      </div>
      <StatusTag label="T043 开发验收" tone="information" />
    </header>
    <section class="lab-panel">
      <div class="lab-section-title">
        <span>01</span>
        <h2>清楚区分每一种状态</h2>
      </div>
      <div class="lab-tags">
        <StatusTag label="待专家复核" tone="pending" /><StatusTag
          label="未检出候选（不代表安全）"
        /><StatusTag label="证据接收失败" tone="error" /><StatusTag
          label="自动分析已完成"
          tone="information"
        />
      </div>
      <CapabilityState
        state="stale"
        title="最近一次内容尚未更新"
        message="网络恢复后重新读取，保留的内容不可当作当前确认结果。"
        retryable
        @retry="notice = '演练：重新读取动作已发出。'"
      />
    </section>
    <div class="lab-grid">
      <section class="lab-panel">
        <div class="lab-section-title">
          <span>02</span>
          <h2>观察表单</h2>
        </div>
        <form novalidate @submit.prevent="save">
          <FormField
            id="observation-note"
            label="观察描述"
            help="描述位置、可见现象与限制，避免未经复核的病害结论。"
            :error="fieldError"
            required
            v-slot="{ controlAttrs }"
          >
            <textarea
              v-bind="controlAttrs"
              v-model="note"
              rows="4"
              :readonly="submit.state.status === 'submitting'"
            /></FormField
          ><FormActions
            :pending="submit.state.status === 'submitting'"
            submit-label="提交演练"
            cancel-label="清空演练输入"
            @cancel="resetForm"
          />
        </form>
        <button
          v-if="submit.state.status === 'submitting'"
          type="button"
          class="lab-control"
          @click="releaseDemo"
        >
          让演练适配器返回结果
        </button>
        <p ref="resultNotice" role="status" aria-live="polite" tabindex="-1">{{ notice }}</p>
      </section>
      <section class="lab-panel">
        <div class="lab-section-title">
          <span>03</span>
          <h2>采集阶段分离</h2>
        </div>
        <CapturePanel :items="files" available @select="selectFiles" @retry="retryUpload" />
        <div class="lab-controls">
          <button type="button" @click="showQueuedUpload">展示上传队列</button>
          <button type="button" @click="showUnconfirmedReceipt">展示待确认接收</button>
          <button type="button" @click="showUploadFailure">展示接收失败</button
          ><button
            type="button"
            @click="
              files = [
                { id: 'fixture', name: 'SIM 红砖立面观察.jpg', state: 'received', evidenceId: A },
              ]
            "
          >
            展示接收状态
          </button>
        </div>
        <p class="lab-note">选择的文件只展示名称，不读取或发送文件内容。</p>
      </section>
    </div>
    <section class="lab-panel">
      <div class="lab-section-title">
        <span>04</span>
        <h2>不透明游标分页</h2>
      </div>
      <label for="table-mode">演练响应</label
      ><select id="table-mode" v-model="tableMode" @change="reloadTable">
        <option value="ready">有记录</option>
        <option value="empty">授权空列表</option>
        <option value="failed">服务暂不可用</option>
        <option value="denied">无权访问</option></select
      ><RecordTable
        caption="SIM 观察点列表"
        :columns="columns"
        :rows="pager.state.data?.items ?? []"
        :state="pager.state.status"
        :pending="pager.state.pending"
        :has-next="!!pager.state.data?.next_cursor"
        :evaluated-at="pager.state.data?.evaluated_at"
        :error-message="tableError?.message"
        @next="pager.next()"
        @retry="pager.next()"
      />
    </section>
    <section class="lab-panel">
      <div class="lab-section-title">
        <span>05</span>
        <h2>按运行编号恢复状态查询</h2>
      </div>
      <div class="lab-controls">
        <label for="run-status">适配器下一次返回的状态</label
        ><select id="run-status" v-model="runStatus">
          <option value="queued">等待执行</option>
          <option value="running">正在执行</option>
          <option value="delayed">执行延迟</option>
          <option value="awaiting_human">等待人工处理</option>
          <option value="cancel_requested">取消请求待确认</option>
          <option value="succeeded">自动处理已完成</option>
          <option value="failed">处理失败</option>
          <option value="cancelled">后台已取消</option></select
        ><button type="button" @click="restoreRun">重新创建组件并查询</button>
      </div>
      <WorkflowSteps
        :run="monitorRef.state.data"
        :pending="monitorRef.state.pending"
        @refresh="monitorRef.refresh()"
        @stop-reading="monitorRef.stopReading()"
      />
    </section>
  </main>
</template>
<style scoped>
.lab {
  max-width: 1280px;
  margin: 0 auto;
  padding: 40px 32px;
}
.lab-heading {
  display: flex;
  justify-content: space-between;
  gap: 24px;
  align-items: flex-start;
  margin-bottom: 32px;
}
.lab-heading > div {
  min-width: 0;
}
.lab-heading p {
  color: var(--ct-muted);
  max-width: 800px;
  margin: 8px 0;
}
.lab-eyebrow {
  font-size: 13px;
  letter-spacing: 1px;
}
.lab-heading h1 {
  font-size: 28px;
  margin: 8px 0;
}
.lab-panel {
  min-width: 0;
  padding: 24px;
  margin-bottom: 24px;
  border: 1px solid var(--ct-border);
  border-radius: 12px;
  background: var(--ct-surface);
}
.lab-section-title {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 20px;
}
.lab-section-title span {
  color: var(--ct-brand);
  background: var(--ct-background);
  border-radius: 8px;
  padding: 6px 10px;
  font-size: 13px;
}
.lab-section-title h2 {
  font-size: 18px;
  margin: 0;
}
.lab-tags,
.lab-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-bottom: 16px;
}
.lab-tags {
  margin-bottom: 24px;
}
.lab-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 24px;
}
.lab-control {
  margin-top: 16px;
}
.lab-note {
  color: var(--ct-muted);
  font-size: 13px;
}
select {
  border: 1px solid var(--ct-muted);
  border-radius: 8px;
  padding: 8px;
  margin: 0 0 16px 12px;
  max-width: 100%;
}
label {
  font-size: 14px;
}
textarea {
  resize: vertical;
}
p {
  overflow-wrap: anywhere;
}
@media (max-width: 900px) {
  .lab-grid {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
@media (max-width: 520px) {
  .lab {
    padding: 24px 16px;
  }
  .lab-panel {
    padding: 16px;
  }
  .lab-heading {
    flex-direction: column;
  }
  .lab-heading h1 {
    font-size: 24px;
  }
  .lab-controls > button {
    width: 100%;
  }
  select {
    margin-left: 0;
  }
}
</style>
