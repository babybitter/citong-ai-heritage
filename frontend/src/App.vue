<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from 'vue'
import { RouterView, useRoute } from 'vue-router'
import AppShell from './components/shell/AppShell.vue'
import BrandMark from './components/shell/BrandMark.vue'
import type { ShellContext } from './components/shell/contracts'
import { workspace } from './state/workspace.ts'
import { navigationFor } from './domain/navigation.ts'
import { router, refreshWorkspace } from './router.ts'

const route = useRoute()
const state = workspace.state
const shellContext = computed<ShellContext>(() =>
  state.context === 'ready' && state.capabilities
    ? {
        state: 'ready',
        project: state.capabilities.project,
        navigation: navigationFor(state.capabilities.navigation_keys),
      }
    : { state: state.context === 'ready' ? 'failed' : state.context },
)
const progress = computed(() =>
  state.sessionState === 'checking'
    ? '正在确认登录状态…'
    : state.sessionState === 'authenticated'
      ? '正在打开工作空间…'
      : '正在退出工作空间…',
)
async function changeProject(projectId: string) {
  if (state.revalidating) return
  workspace.clearContext()
  await router.push({ name: 'project-home', params: { projectId } })
}
async function navigate(key: string) {
  if (state.revalidating) return
  const project = state.capabilities?.project
  if (key === 'home' && project)
    await router.push({ name: 'project-home', params: { projectId: project.id } })
}
async function logout(retry = false) {
  await workspace.logout(retry)
  if (state.sessionState === 'anonymous') await router.replace({ name: 'login' })
}
async function retry() {
  await refreshWorkspace()
}
async function returnLogin() {
  workspace.goToLogin()
  await router.replace({ name: 'login' })
}
function regainFocus() {
  if (document.visibilityState === 'visible' && state.sessionState === 'authenticated')
    void refreshWorkspace()
}
onMounted(() => window.addEventListener('focus', regainFocus))
onBeforeUnmount(() => window.removeEventListener('focus', regainFocus))
</script>

<template>
  <RouterView v-if="route.name === 'not-found'" />
  <main
    v-else-if="
      state.sessionState === 'checking' ||
      state.sessionState === 'logging-out' ||
      (state.sessionState === 'authenticated' && route.name === 'login')
    "
    class="ct-standalone"
    aria-busy="true"
  >
    <BrandMark />
    <h1>{{ progress }}</h1>
    <p role="status">请稍候。</p>
  </main>
  <main
    v-else-if="state.sessionState === 'unavailable' && route.name !== 'login'"
    class="ct-standalone"
  >
    <BrandMark />
    <h1>暂时无法确认登录状态</h1>
    <p role="alert">登录服务无法连接。请检查网络后重试。</p>
    <button class="ct-primary-button" type="button" @click="retry">重新连接</button>
    <button type="button" @click="returnLogin">前往登录</button>
  </main>
  <main v-else-if="state.sessionState === 'logout-unconfirmed'" class="ct-standalone">
    <BrandMark />
    <h1>退出尚未确认</h1>
    <p role="alert">{{ state.notice }}</p>
    <div class="ct-button-row">
      <button class="ct-primary-button" type="button" @click="logout(true)">重试退出</button
      ><button type="button" @click="returnLogin">返回登录</button>
    </div>
  </main>
  <AppShell
    v-else-if="state.sessionState === 'authenticated' && state.account"
    :account="state.account"
    :context="shellContext"
    :project-options="state.projects"
    :pending-project-id="state.pendingProjectId"
    :revalidating="state.revalidating"
    :symbol-approved="false"
    @request-project-change="changeProject"
    @request-logout="logout()"
    @retry-context="retry"
    @navigate="navigate"
  >
    <RouterView />
  </AppShell>
  <RouterView v-else />
</template>
