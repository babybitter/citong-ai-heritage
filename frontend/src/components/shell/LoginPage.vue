<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import BrandMark from './BrandMark.vue'
import type { AuthFormFailure, LoginCredentials } from './contracts'

const props = withDefaults(
  defineProps<{
    pending?: boolean
    failure?: AuthFormFailure
    backgroundUrl?: string
    symbolApproved?: boolean
    notice?: string
    canRetryConnection?: boolean
  }>(),
  { pending: false, symbolApproved: false },
)
const emit = defineEmits<{ submit: [credentials: LoginCredentials]; retryConnection: [] }>()
const id = useId()
const loginHandle = ref('')
const password = ref('')
const errorRegion = ref<HTMLElement>()
const imageUnavailable = ref(false)
const largeViewport = ref(false)
let viewport: MediaQueryList | undefined
function viewportChanged(event: MediaQueryListEvent) {
  largeViewport.value = event.matches
}
onMounted(() => {
  viewport = window.matchMedia('(min-width: 901px)')
  largeViewport.value = viewport.matches
  viewport.addEventListener('change', viewportChanged)
})
onBeforeUnmount(() => viewport?.removeEventListener('change', viewportChanged))
const messages = {
  'invalid-credentials': '账号或密码不正确，请核对后重试。',
  'rate-limited': '尝试次数较多，请稍后再试。',
  unavailable: '登录服务暂时不可用，请稍后重试。',
  network: '暂时无法连接，请检查网络后重试。',
  validation: '请检查账号和密码的填写格式。',
} as const
const errorMessage = computed(() =>
  props.failure ? props.failure.feedback?.message || messages[props.failure.kind] : '',
)
watch(
  () => props.failure,
  async (failure) => {
    if (failure) {
      await nextTick()
      errorRegion.value?.focus()
    }
  },
)
watch(
  () => props.backgroundUrl,
  () => {
    imageUnavailable.value = false
  },
)

function submit() {
  if (props.pending) return
  const credentials = {
    login_handle: loginHandle.value.trim().toLowerCase(),
    password: password.value,
  }
  password.value = ''
  emit('submit', credentials)
}
</script>

<template>
  <main class="ct-ui ct-login">
    <section class="ct-login__story" aria-label="古建预防性保护">
      <img
        v-if="largeViewport && backgroundUrl && !imageUnavailable"
        class="ct-login__background"
        :src="backgroundUrl"
        alt=""
        fetchpriority="high"
        decoding="async"
        @error="imageUnavailable = true"
      />
      <div class="ct-login__story-copy">
        <p class="ct-login__eyebrow">砖石古建 · 预防性保护</p>
        <h2>让每次巡检<br />留下可复核的依据</h2>
        <p>从现场取证到专家复核，保留变化、判断与后续处置的来路。</p>
      </div>
    </section>
    <section class="ct-login__panel" :aria-labelledby="`${id}-title`">
      <div class="ct-login__form-wrap">
        <BrandMark :symbol-approved="symbolApproved" />
        <h1 :id="`${id}-title`">登录工作空间</h1>
        <p class="ct-login__description">使用已分配的账号继续工作。</p>
        <p v-if="notice" class="ct-login__notice" role="status">{{ notice }}</p>
        <form :aria-busy="pending" @submit.prevent="submit">
          <label :for="`${id}-account`">账号</label>
          <input
            :id="`${id}-account`"
            v-model="loginHandle"
            name="username"
            autocomplete="username"
            autocapitalize="none"
            spellcheck="false"
            maxlength="64"
            required
            :disabled="pending"
            :aria-invalid="failure?.fields?.includes('login_handle') || undefined"
            :aria-describedby="`${id}-error`"
          />
          <label :for="`${id}-password`">密码</label>
          <input
            :id="`${id}-password`"
            v-model="password"
            name="password"
            type="password"
            autocomplete="current-password"
            maxlength="128"
            required
            :disabled="pending"
            :aria-invalid="failure?.fields?.includes('password') || undefined"
            :aria-describedby="`${id}-error`"
          />
          <p
            :id="`${id}-error`"
            ref="errorRegion"
            class="ct-login__error"
            aria-live="polite"
            tabindex="-1"
          >
            {{ errorMessage }}
            <span v-if="failure?.feedback?.requestId"
              >请求编号：{{ failure.feedback.requestId }}</span
            >
          </p>
          <button class="ct-login__submit" type="submit" :disabled="pending">
            {{ pending ? '正在验证…' : '登录' }}
          </button>
          <button
            v-if="canRetryConnection"
            class="ct-login__reconnect"
            type="button"
            @click="emit('retryConnection')"
          >
            重新连接登录服务
          </button>
        </form>
        <p class="ct-login__support">如需开通账号或恢复访问，请联系项目负责人。</p>
      </div>
    </section>
  </main>
</template>

<style scoped>
.ct-login {
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) minmax(360px, 1fr);
  min-height: 100dvh;
}
.ct-login__story {
  position: relative;
  display: flex;
  align-items: end;
  padding: 32px;
  overflow: hidden;
}
.ct-login__background {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: cover;
  object-position: left center;
}
.ct-login__story-copy {
  position: relative;
  max-width: 560px;
  padding: 24px;
  background: var(--ct-surface);
  border-radius: var(--ct-radius-panel);
}
.ct-login__eyebrow {
  color: var(--ct-brand);
  font-size: var(--ct-font-label);
}
.ct-login h1,
.ct-login h2 {
  font-size: var(--ct-font-heading);
  line-height: 1.45;
}
.ct-login__panel {
  display: flex;
  justify-content: center;
  align-items: center;
  min-width: 0;
  padding: 32px;
  background: var(--ct-surface);
}
.ct-login__form-wrap {
  width: 100%;
  max-width: 400px;
}
.ct-login__form-wrap h2 {
  margin: 32px 0 8px;
}
.ct-login__form-wrap h1 {
  margin: 32px 0 8px;
}
.ct-login__notice {
  padding: 8px 12px;
  border-left: 3px solid var(--ct-brand);
  background: var(--ct-background);
  color: var(--ct-text);
  font-size: 14px;
}
.ct-login__description,
.ct-login__support {
  color: var(--ct-muted);
}
.ct-login__reconnect {
  margin-top: 12px;
  width: 100%;
}
.ct-login form {
  margin-top: 24px;
}
.ct-login label {
  display: block;
  margin: 16px 0 8px;
  font-size: var(--ct-font-label);
}
.ct-login input {
  display: block;
  width: 100%;
  padding: 8px 12px;
  border: 1px solid var(--ct-muted);
  border-radius: var(--ct-radius-control);
  color: var(--ct-text);
  background: var(--ct-surface);
}
.ct-login input[aria-invalid='true'] {
  border-color: var(--ct-error);
}
.ct-login__error {
  min-height: 24px;
  margin: 12px 0;
  color: var(--ct-error);
  font-size: var(--ct-font-label);
}
.ct-login__submit {
  width: 100%;
  border: 0;
  padding: 12px 24px;
  color: var(--ct-surface);
  background: var(--ct-brand);
  border-radius: var(--ct-radius-control);
}
.ct-login__submit:disabled {
  color: var(--ct-muted);
  background: var(--ct-background);
  border: 1px solid var(--ct-border);
}
.ct-login__support {
  margin-top: 24px;
  font-size: var(--ct-font-metadata);
}
@media (max-width: 900px) {
  .ct-login {
    display: block;
  }
  .ct-login__story {
    display: none;
  }
  .ct-login__panel {
    min-height: 100dvh;
  }
}
@media (max-width: 520px) {
  .ct-login__panel {
    padding: 24px 16px;
  }
}
</style>
