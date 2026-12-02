<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, useId } from 'vue'
import BrandMark from './BrandMark.vue'
import ShellNavigation from './ShellNavigation.vue'
import type { AccountSummary, ProjectOption, ShellContext } from './contracts'

const props = withDefaults(
  defineProps<{
    account: AccountSummary
    context: ShellContext
    projectOptions: readonly ProjectOption[]
    pendingProjectId?: string
    dirtyCount?: number
    logoutPending?: boolean
    symbolApproved?: boolean
    revalidating?: boolean
  }>(),
  { dirtyCount: 0, logoutPending: false, symbolApproved: false, revalidating: false },
)
const emit = defineEmits<{
  navigate: [key: string]
  requestProjectChange: [projectId: string]
  requestLogout: []
  retryContext: []
}>()
const id = useId()
const drawer = ref<HTMLDialogElement>()
const menuButton = ref<HTMLButtonElement>()
const selectedProjectId = computed(() =>
  props.context.state === 'ready' ? props.context.project.id : '',
)
const navigation = computed(() => (props.context.state === 'ready' ? props.context.navigation : []))
const stateText = computed(
  () =>
    ({
      ready: '',
      loading: '正在获取当前项目的访问权限…',
      empty: '当前没有可访问的项目。请联系项目负责人确认安排。',
      stale: '项目权限已变化，请重新获取当前访问范围。',
      failed: '暂时无法获取项目，请重试。',
      denied: '当前没有访问此项目的权限。请返回可访问的项目。',
      unavailable: '当前项目的工作页面暂未开放。请联系项目负责人确认工作安排。',
    })[props.context.state],
)

function requestProjectChange(event: Event) {
  const select = event.target as HTMLSelectElement
  const requested = select.value
  select.value = selectedProjectId.value
  if (props.revalidating) return
  if (
    requested &&
    requested !== selectedProjectId.value &&
    props.projectOptions.some((project) => project.id === requested)
  ) {
    emit('requestProjectChange', requested)
  }
}
function closeDrawer() {
  drawer.value?.close()
}
function navigate(key: string) {
  if (props.revalidating) return
  closeDrawer()
  emit('navigate', key)
}
function openDrawer() {
  drawer.value?.showModal()
}
function trapTab(event: KeyboardEvent) {
  if (event.key !== 'Tab' || !drawer.value?.open) return
  const controls = [
    ...drawer.value.querySelectorAll<HTMLElement>(
      'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ].filter((element) => element.getClientRects().length && !element.hidden)
  const first = controls[0]
  const last = controls.at(-1)
  if (!first || !last) {
    event.preventDefault()
    drawer.value.focus()
    return
  }
  if (
    event.shiftKey &&
    (document.activeElement === first || !drawer.value.contains(document.activeElement))
  ) {
    event.preventDefault()
    last.focus()
  } else if (
    !event.shiftKey &&
    (document.activeElement === last || !drawer.value.contains(document.activeElement))
  ) {
    event.preventDefault()
    first.focus()
  }
}
function guardProtectedAction(event: Event) {
  if (props.revalidating) {
    event.preventDefault()
    event.stopPropagation()
  }
}
function returnFocus() {
  if (menuButton.value?.getClientRects().length) menuButton.value.focus()
}
function resized(event: MediaQueryListEvent) {
  if (event.matches) closeDrawer()
}
let desktop: MediaQueryList | undefined
onMounted(() => {
  desktop = window.matchMedia('(min-width: 901px)')
  desktop.addEventListener('change', resized)
})
onBeforeUnmount(() => desktop?.removeEventListener('change', resized))
</script>

<template>
  <div class="ct-ui ct-shell">
    <a class="ct-shell__skip" :href="`#${id}-content`">跳到主要内容</a>
    <aside class="ct-shell__sidebar" aria-label="工作空间">
      <BrandMark :symbol-approved="symbolApproved" />
      <span class="ct-shell__brand-note">让保护有据可循</span>
      <p class="ct-shell__section-name">古建巡检与复核</p>
      <ShellNavigation :entries="navigation" :blocked="revalidating" @navigate="navigate" />
    </aside>
    <div class="ct-shell__workspace">
      <header class="ct-shell__header">
        <button
          ref="menuButton"
          class="ct-shell__menu"
          type="button"
          aria-haspopup="dialog"
          :aria-controls="`${id}-menu`"
          @click="openDrawer"
        >
          菜单
        </button>
        <div class="ct-shell__project">
          <label :for="`${id}-project`">当前项目</label>
          <select
            :id="`${id}-project`"
            :value="selectedProjectId"
            :disabled="context.state === 'loading' || !!pendingProjectId"
            :aria-disabled="revalidating || undefined"
            @change="requestProjectChange"
          >
            <option value="" disabled>请选择可访问的项目</option>
            <option v-for="project in projectOptions" :key="project.id" :value="project.id">
              {{ project.name }}
            </option>
          </select>
        </div>
        <span class="ct-shell__account">{{ account.display_name }}</span>
        <button
          class="ct-shell__logout"
          type="button"
          :disabled="logoutPending"
          @click="emit('requestLogout')"
        >
          {{ logoutPending ? '正在退出…' : '退出' }}
        </button>
      </header>
      <p v-if="dirtyCount > 0" class="ct-shell__drafts">
        有 {{ dirtyCount }} 项尚未提交的修改。离开前请确认保存或舍弃。
      </p>
      <main
        :id="`${id}-content`"
        class="ct-shell__content"
        tabindex="-1"
        :aria-busy="context.state === 'loading' || revalidating"
        @click.capture="guardProtectedAction"
      >
        <div class="ct-shell__state" aria-live="polite">
          <p v-if="revalidating" role="status">正在确认当前访问权限…</p>
          <template v-if="context.state !== 'ready'">
            <p>{{ stateText }}</p>
            <button v-if="context.state !== 'loading'" type="button" @click="emit('retryContext')">
              重新获取
            </button>
          </template>
        </div>
        <slot v-if="context.state === 'ready'" :project="context.project" />
      </main>
    </div>
    <dialog
      :id="`${id}-menu`"
      ref="drawer"
      class="ct-shell__drawer"
      :aria-labelledby="`${id}-menu-title`"
      @keydown="trapTab"
      @close="returnFocus"
    >
      <div class="ct-shell__drawer-heading">
        <h2 :id="`${id}-menu-title`">项目菜单</h2>
        <button type="button" @click="closeDrawer">关闭</button>
      </div>
      <ShellNavigation :entries="navigation" :blocked="revalidating" @navigate="navigate" />
    </dialog>
  </div>
</template>

<style scoped>
.ct-shell {
  min-height: 100dvh;
  display: grid;
  grid-template-columns: var(--ct-sidebar) minmax(0, 1fr);
}
.ct-shell__sidebar {
  min-width: 0;
  padding: 24px 16px;
  background: var(--ct-surface);
  border-right: 1px solid var(--ct-border);
}
.ct-shell__brand-note {
  display: block;
  color: var(--ct-muted);
  font-size: 13px;
  margin-top: 4px;
}
.ct-shell__section-name {
  margin: 24px 0 12px;
  color: var(--ct-muted);
  font-size: var(--ct-font-metadata);
}
.ct-shell__workspace {
  min-width: 0;
}
.ct-shell__header {
  display: flex;
  align-items: center;
  gap: 16px;
  min-height: var(--ct-header);
  padding: 8px 24px;
  border-bottom: 1px solid var(--ct-border);
  background: var(--ct-surface);
}
.ct-shell__project {
  min-width: 0;
  flex: 1;
  display: flex;
  align-items: center;
  gap: 8px;
}
.ct-shell__project label {
  flex-shrink: 0;
  color: var(--ct-muted);
  font-size: var(--ct-font-label);
}
.ct-shell__project select {
  min-width: 0;
  max-width: 440px;
  width: 100%;
  border: 1px solid var(--ct-muted);
  border-radius: var(--ct-radius-control);
  padding: 8px;
  color: var(--ct-text);
  background: var(--ct-surface);
}
.ct-shell__account {
  max-width: 180px;
  overflow-wrap: anywhere;
  font-size: var(--ct-font-label);
}
.ct-shell button {
  border: 1px solid var(--ct-muted);
  border-radius: var(--ct-radius-control);
  padding: 8px 12px;
  color: var(--ct-text);
  background: var(--ct-surface);
}
.ct-shell__menu {
  display: none;
}
.ct-shell__drafts {
  margin: 0;
  padding: 8px 24px;
  background: var(--ct-surface);
  color: var(--ct-pending);
  font-size: var(--ct-font-label);
}
.ct-shell__content {
  width: 100%;
  max-width: var(--ct-content-max);
  margin: 0 auto;
  padding: 24px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.ct-shell__state:empty {
  display: none;
}
.ct-shell__state {
  color: var(--ct-muted);
  max-width: 680px;
  margin: 48px auto;
  padding: 32px;
  background: var(--ct-surface);
  border: 1px solid var(--ct-border);
  border-radius: var(--ct-radius-panel);
}
.ct-shell__drawer {
  width: min(320px, calc(100vw - 32px));
  max-height: calc(100dvh - 32px);
  margin: 16px auto 16px 16px;
  padding: 16px;
  border: 1px solid var(--ct-border);
  border-radius: var(--ct-radius-panel);
  color: var(--ct-text);
  background: var(--ct-surface);
}
.ct-shell__drawer::backdrop {
  background: rgb(36 51 47 / 45%);
}
.ct-shell__drawer-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}
.ct-shell__drawer h2 {
  margin: 0;
  font-size: var(--ct-font-body);
}
.ct-shell__skip {
  position: absolute;
  left: 16px;
  top: -100px;
  padding: 8px 16px;
  background: var(--ct-surface);
  color: var(--ct-brand);
  z-index: 5;
}
.ct-shell__skip:focus {
  top: 8px;
}
@media (max-width: 900px) {
  .ct-shell {
    display: block;
  }
  .ct-shell__sidebar {
    display: none;
  }
  .ct-shell__menu {
    display: block;
  }
}
@media (max-width: 520px) {
  .ct-shell__header {
    padding: 8px 16px;
    gap: 8px;
    flex-wrap: wrap;
  }
  .ct-shell__project {
    order: 3;
    flex-basis: 100%;
  }
  .ct-shell__account {
    flex: 1;
  }
  .ct-shell__content {
    padding: 16px;
  }
  .ct-shell__drafts {
    padding: 8px 16px;
  }
}
</style>
