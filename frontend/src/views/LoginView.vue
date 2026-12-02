<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'
import LoginPage from '../components/shell/LoginPage.vue'
import { workspace } from '../state/workspace.ts'
import { safeReturn } from '../domain/navigation.ts'
import type { Credentials } from '../services/contracts.ts'
import background from '../assets/brand/ct-login-heritage-v01.jpg'
import { refreshWorkspace } from '../router.ts'

const route = useRoute()
const router = useRouter()
async function submit(credentials: Credentials) {
  const success = await workspace.login(credentials)
  // The form already cleared its password. Never persist a retry payload.
  credentials.password = ''
  if (success) await router.replace(safeReturn(route.query) || { name: 'workspace' })
}
</script>

<template>
  <LoginPage
    :pending="workspace.state.loginPending"
    :failure="
      workspace.state.sessionState === 'unavailable'
        ? { kind: 'unavailable' }
        : workspace.state.loginFailure
          ? {
              kind: workspace.state.loginFailure,
              fields: workspace.state.loginErrorFields,
              feedback: workspace.state.loginFeedback ?? undefined,
            }
          : undefined
    "
    :can-retry-connection="workspace.state.sessionState === 'unavailable'"
    :notice="workspace.state.notice"
    :background-url="background"
    :symbol-approved="false"
    @submit="submit"
    @retry-connection="refreshWorkspace"
  />
</template>
