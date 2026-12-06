<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import { workspace } from '../state/workspace.ts'
import { ApiFailure, failureFeedback } from '../services/transport.ts'
import {
  models,
  templates,
  roleNames,
  statuses,
  readMembers,
  readSettings,
  readRegistry,
  writeBusiness,
  type Member,
} from '../services/project-business.ts'
const route = useRoute(),
  ws = workspace.state
const pane = computed(() =>
  route.name === 'project-members'
    ? 'members'
    : route.name === 'project-models'
      ? 'models'
      : 'config',
)
const project = computed(() =>
  ws.context === 'ready' &&
  ws.capabilities?.project.id === route.params.projectId &&
  ws.capabilities.navigation_keys.includes(pane.value)
    ? ws.capabilities.project.id
    : '',
)
const members = shallowRef<Member[]>([]),
  history = shallowRef<Member[]>([]),
  selected = shallowRef<Member | null>(null)
const config = shallowRef<Awaited<ReturnType<typeof readSettings>> | null>(null),
  registry = shallowRef<Awaited<ReturnType<typeof readRegistry>> | null>(null)
const model = ref<keyof typeof models>('manual'),
  template = ref<keyof typeof templates>('inspection-reading-template-v1')
const roles = ref<Member['role_codes']>([]),
  status = ref<Member['status']>('active'),
  reason = ref(''),
  notice = ref(''),
  busy = ref(false)
const availableRoles = (Object.keys(roleNames) as (keyof typeof roleNames)[]).filter(
  (k) => k !== 'PROJECT_MANAGER',
)
let controller: AbortController | undefined
function clear() {
  controller?.abort()
  members.value = []
  history.value = []
  selected.value = null
  config.value = null
  registry.value = null
  reason.value = ''
  notice.value = ''
  busy.value = false
}
async function run(work: (s: AbortSignal) => Promise<void>) {
  if (!project.value || ws.revalidating) return
  controller?.abort()
  const c = new AbortController()
  controller = c
  busy.value = true
  notice.value = ''
  try {
    await work(c.signal)
  } catch (e) {
    if (!c.signal.aborted) {
      if (e instanceof ApiFailure && [401, 403, 404].includes(e.status)) {
        clear()
        if (e.status === 401) workspace.invalidateSession()
      }
      notice.value = failureFeedback(e).message
    }
  } finally {
    if (!c.signal.aborted) busy.value = false
  }
}
async function load() {
  clear()
  await run(async (s) => {
    if (pane.value === 'members') {
      const r = await readMembers(project.value, null, s)
      if (!s.aborted) members.value = r
    } else if (pane.value === 'config') {
      const r = await readSettings(project.value, s)
      if (!s.aborted) {
        config.value = r
        template.value = r.selected
      }
    } else {
      const r = await readRegistry(project.value, s)
      if (!s.aborted) {
        registry.value = r
        model.value = r.current.selected
      }
    }
  })
}
watch([project, pane, () => ws.account?.id, () => ws.capabilities?.authorization_version], load, {
  immediate: true,
  flush: 'sync',
})
onBeforeUnmount(clear)
async function edit(m: Member) {
  selected.value = m
  status.value = m.status
  roles.value = [...m.role_codes]
  history.value = []
  reason.value = ''
  await run(async (s) => {
    const r = await readMembers(project.value, m.member_id, s)
    if (!s.aborted) history.value = r
  })
}
function restoreMember(row: Member) {
  roles.value = [...row.role_codes]
  status.value = row.status
}
const modelKeys = ref(new Map<string, string>())
async function save() {
  if (!reason.value.trim() || !ws.csrf) return
  const csrf = ws.csrf,
    p = project.value
  let path = '',
    body: object
  if (pane.value === 'members' && selected.value?.editable) {
    if (
      status.value !== selected.value.status &&
      status.value !== 'active' &&
      !window.confirm(
        `确认将“${selected.value.display_name}”在本项目的成员状态改为“${statuses[status.value]}”？\n变更理由：${reason.value.trim()}`,
      )
    )
      return
    path = '/administration/members/' + selected.value.member_id
    body = {
      expected_version: selected.value.version,
      status: status.value,
      roles: roles.value,
      reason: reason.value.trim(),
    }
  } else if (pane.value === 'config' && config.value) {
    path = '/administration/settings'
    body = {
      expected_version: config.value.version,
      selected: template.value,
      reason: reason.value.trim(),
    }
  } else if (pane.value === 'models' && registry.value) {
    path = '/vision/models/select'
    body = {
      expected_version: registry.value.current.version,
      selected: model.value,
      reason: reason.value.trim(),
    }
  } else return
  const fingerprint = JSON.stringify([ws.account?.id, p, path, body])
  const key = modelKeys.value.get(fingerprint) || crypto.randomUUID()
  modelKeys.value.set(fingerprint, key)
  let ok = false
  await run(async (s) => {
    await writeBusiness(p, path, body, csrf, key, s)
    if (!s.aborted) {
      modelKeys.value.delete(fingerprint)
      ok = true
    }
  })
  if (ok) {
    await load()
    notice.value = '已保存。'
  }
}
const changed = computed(() =>
  pane.value === 'members'
    ? !!selected.value?.editable &&
      roles.value.length > 0 &&
      (status.value !== selected.value.status ||
        [...roles.value].sort().join() !== [...selected.value.role_codes].sort().join())
    : pane.value === 'models'
      ? !!registry.value && model.value !== registry.value.current.selected
      : !!config.value && template.value !== config.value.selected,
)
</script>
<template>
  <main v-if="project">
    <h1>{{ pane === 'members' ? '项目成员' : pane === 'models' ? '模型版本' : '项目配置' }}</h1>
    <button type="button" :disabled="busy" @click="load">重新读取</button>
    <p role="status">{{ busy ? '正在处理…' : notice }}</p>
    <template v-if="pane === 'members'"
      ><ul>
        <li v-for="m in members" :key="m.member_id">
          <button :disabled="busy" @click="edit(m)">{{ m.display_name }}</button> ·
          {{ m.role_codes.map((r) => roleNames[r]).join('、') }} · {{ statuses[m.status] }} · v{{
            m.version
          }}
        </li>
      </ul>
      <section v-if="selected">
        <h2>{{ selected.display_name }}</h2>
        <p>
          当前角色 {{ selected.role_codes.map((r) => roleNames[r]).join('、') }}，状态
          {{ statuses[selected.status] }}。
        </p>
        <fieldset v-if="selected.editable">
          <legend>变更后</legend>
          <label v-for="r in availableRoles" :key="r"
            ><input type="checkbox" v-model="roles" :value="r" />{{ roleNames[r] }}</label
          ><label
            >成员状态<select v-model="status">
              <option v-for="(label, k) in statuses" :key="k" :value="k">{{ label }}</option>
            </select></label
          >
          <p>保存后，下次项目请求按新角色校验。专家签认另行核对资质和任命。</p>
        </fieldset>
        <ul>
          <li v-for="v in history" :key="v.version">
            v{{ v.version }} · {{ v.role_codes.map((r) => roleNames[r]).join('、') }} ·
            {{ statuses[v.status] }} · {{ v.reason }} · {{ v.created_at }}
            <button
              v-if="
                selected.editable &&
                v.version !== selected.version &&
                !v.role_codes.includes('PROJECT_MANAGER')
              "
              @click="restoreMember(v)"
            >
              回填此版本
            </button>
          </li>
        </ul>
      </section></template
    >
    <section v-if="pane === 'config' && config">
      <h2>知识辅助模板</h2>
      <p>
        当前 {{ templates[config.selected] }} · v{{
          config.version
        }}。选项对本项目后续请求生效，既有记录保留原模板。
      </p>
      <label
        >新值<select v-model="template">
          <option v-for="(label, k) in templates" :key="k" :value="k">{{ label }}</option>
        </select></label
      >
      <p>量测模板增加比例尺、单位与误差核对要求。人工复核要求对两种模板均生效。</p>
      <ol>
        <li v-for="h in config.history" :key="h.version">
          v{{ h.version }} · {{ templates[h.previous] }} → {{ templates[h.selected] }} ·
          {{ h.reason }} · {{ h.created_at }} · {{ h.actor_id }}
          <button @click="template = h.previous">回填旧值</button>
        </li>
      </ol>
      <RouterLink
        v-if="ws.capabilities?.navigation_keys.includes('sop')"
        :to="{ name: 'project-sop', params: { projectId: project } }"
        >查看和管理 SOP 规则版本</RouterLink
      >
    </section>
    <section v-if="pane === 'models' && registry">
      <article v-for="card in registry.cards" :key="card.version">
        <h2>{{ models[card.version] }}</h2>
        <p>{{ card.scope }}</p>
        <p>
          留出集准确率 {{ (card.accuracy * 100).toFixed(1) }}%，正类召回
          {{ (card.recall * 100).toFixed(1) }}%，精确率 {{ (card.precision * 100).toFixed(1) }}%。
        </p>
        <p>
          得分低于 {{ card.thresholds[0]?.toFixed(3) }} 为未检出，达到
          {{ card.thresholds[1]?.toFixed(3) }} 为候选，中间为灰区。得分用于图像级复核。
        </p>
        <details>
          <summary>数据、评估与权重摘要</summary>
          <p>数据 {{ card.data }}</p>
          <p>评估 {{ card.evaluation }}</p>
          <p>权重 {{ card.weights }}</p>
        </details>
      </article>
      <p>
        当前 {{ models[registry.current.selected] }} · v{{
          registry.current.version
        }}。新选择只用于后续提交任务。
      </p>
      <label
        >新值<select v-model="model">
          <option
            v-for="(label, k) in models"
            :key="k"
            :value="k"
            :disabled="k !== 'manual' && !registry.research"
          >
            {{ label }}
          </option>
        </select></label
      >
      <ol>
        <li v-for="h in registry.history" :key="h.version">
          v{{ h.version }} · {{ models[h.prior] }} → {{ models[h.selected] }} · {{ h.reason }} ·
          {{ h.created_at }} {{ h.actor }} <button @click="model = h.prior">回填旧值</button>
        </li>
      </ol>
    </section>
    <form v-if="changed" @submit.prevent="save">
      <label>变更理由<textarea v-model="reason" required maxlength="2000" /></label
      ><button :disabled="busy || !reason.trim()">保存新版本</button>
    </form>
  </main>
</template>
