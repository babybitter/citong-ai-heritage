<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { localEngine, prepareDictation } from '../../domain/local-dictation.ts'
const props = defineProps<{ actor: string }>()
const emit = defineEmits<{ confirmed: [text: string] }>()
const open = ref(false),
  consent = ref(''),
  original = ref(''),
  edited = ref(''),
  audio = ref(''),
  notice = ref(''),
  phase = ref<'idle' | 'requesting' | 'recording' | 'finishing' | 'review'>('idle'),
  confirmedBy = ref('')
let stream: MediaStream | null = null,
  recorder: MediaRecorder | null = null,
  recognition: Awaited<ReturnType<typeof prepareDictation>> | null = null
let generation = 0,
  limit: ReturnType<typeof setTimeout> | undefined,
  expiry: ReturnType<typeof setTimeout> | undefined
let manualText = false
let recordingUntil = 0,
  retentionUntil = 0
function releaseTracks() {
  stream?.getTracks().forEach((track) => track.stop())
  stream = null
}
function stop() {
  if (phase.value !== 'recording') return
  phase.value = 'finishing'
  clearTimeout(limit)
  if (recorder?.state === 'recording') recorder.stop()
  try {
    recognition?.stop()
  } catch {}
  releaseTracks()
}
function discardRecording() {
  generation++
  recordingUntil = 0
  retentionUntil = 0
  clearTimeout(limit)
  clearTimeout(expiry)
  if (recognition) {
    recognition.onend = null
    recognition.onresult = null
    recognition.onerror = null
    try {
      recognition.abort()
    } catch {}
  }
  if (recorder) {
    recorder.ondataavailable = null
    recorder.onstop = null
    recorder.onerror = null
    if (recorder.state === 'recording') recorder.stop()
  }
  releaseTracks()
  recognition = null
  recorder = null
  phase.value = 'idle'
  if (audio.value) URL.revokeObjectURL(audio.value)
  audio.value = ''
  edited.value = ''
  original.value = ''
  confirmedBy.value = ''
  manualText = false
}
function clear() {
  discardRecording()
  consent.value = ''
  notice.value = ''
}
function withinRetention() {
  if (!retentionUntil || Date.now() < retentionUntil) return true
  clear()
  notice.value = '本段录音和转写已到期清除。'
  return false
}
function checkRecordingTime() {
  if (withinRetention() && recordingUntil && Date.now() >= recordingUntil) stop()
}
function visibilityChanged() {
  checkRecordingTime()
  if (document.visibilityState !== 'hidden') return
  if (phase.value === 'requesting') discardRecording()
  else stop()
}
async function start() {
  if (phase.value !== 'idle') return
  const own = ++generation
  phase.value = 'requesting'
  notice.value = ''
  try {
    if (
      !window.isSecureContext ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === 'undefined'
    )
      throw new Error('浏览器未开放录音，请手工填写。')
    const local = await prepareDictation(localEngine(window), consent.value)
    if (own !== generation) return
    const source = await navigator.mediaDevices.getUserMedia({ audio: true })
    if (own !== generation) {
      source.getTracks().forEach((t) => t.stop())
      return
    }
    stream = source
    recognition = local
    const mic = new MediaRecorder(source, { audioBitsPerSecond: 64000 }),
      chunks: BlobPart[] = []
    recorder = mic
    mic.ondataavailable = (e) => {
      if (own === generation && withinRetention() && e.data.size) chunks.push(e.data)
    }
    mic.onstop = () => {
      if (own !== generation || !withinRetention()) return
      stop()
      if (chunks.length) {
        audio.value = URL.createObjectURL(new Blob(chunks, { type: mic.mimeType }))
        chunks.length = 0
        phase.value = 'review'
      } else {
        discardRecording()
        notice.value = '未收到录音，请重新录音或手工填写。'
      }
    }
    mic.onerror = () => {
      if (own !== generation) return
      notice.value = '录音设备已中断，仍可手工填写观察。'
      stop()
    }
    local.onresult = (e) => {
      if (own === generation && withinRetention()) {
        original.value = Array.from(e.results)
          .filter((r) => r.isFinal)
          .map((r) => r[0].transcript)
          .join('')
          .slice(0, 4000)
        if (!manualText) edited.value = original.value
      }
    }
    local.onerror = () => {
      if (own === generation) {
        notice.value = '本机转写已停止，可回听并手工修订。'
        stop()
      }
    }
    local.onend = () => {
      if (own === generation) stop()
    }
    phase.value = 'recording'
    recordingUntil = Date.now() + 120000
    retentionUntil = Date.now() + 30 * 60000
    mic.start(1000)
    local.start(source.getAudioTracks()[0])
    limit = setTimeout(stop, 120000)
    expiry = setTimeout(clear, 30 * 60000)
  } catch (err) {
    if (own === generation) {
      discardRecording()
      notice.value = err instanceof Error ? err.message : '录音未启动，请手工填写。'
    }
  }
}
function noteEdit() {
  manualText = true
  confirmedBy.value = ''
}
function confirm() {
  if (
    withinRetention() &&
    phase.value === 'review' &&
    edited.value.trim() &&
    edited.value.length <= 2000
  ) {
    manualText = true
    confirmedBy.value = props.actor
    emit('confirmed', edited.value.trim())
  }
}
function toggle() {
  open.value = !open.value
  if (!open.value) clear()
}
onMounted(() => {
  document.addEventListener('visibilitychange', visibilityChanged)
  window.addEventListener('pageshow', checkRecordingTime)
  window.addEventListener('focus', checkRecordingTime)
  window.addEventListener('pagehide', clear)
})
onBeforeUnmount(() => {
  document.removeEventListener('visibilitychange', visibilityChanged)
  window.removeEventListener('pageshow', checkRecordingTime)
  window.removeEventListener('focus', checkRecordingTime)
  window.removeEventListener('pagehide', clear)
  clear()
})
</script>
<template>
  <section class="voice-note" aria-label="本机听写">
    <button type="button" :aria-expanded="open" @click="toggle">
      {{ open ? '关闭听写并清除录音' : '语音辅助记录' }}
    </button>
    <div v-if="open">
      <p>
        录音仅在当前页保存 30 分钟，每段最长 2
        分钟。切到后台会停止录音。核对数字、单位和术语后，可将修订文字带入观察草稿。
      </p>
      <label
        >录音许可记录 <input v-model="consent" :disabled="phase !== 'idle'" maxlength="256"
      /></label>
      <button
        v-if="phase === 'idle' || phase === 'requesting'"
        type="button"
        :disabled="phase === 'requesting' || !consent.trim()"
        @click="start"
      >
        开始本机听写
      </button>
      <button v-if="phase === 'recording'" type="button" @click="stop">停止录音</button>
      <p v-if="phase === 'finishing'" role="status">正在整理本段录音…</p>
      <p v-if="notice" role="status">{{ notice }}</p>
      <template v-if="audio"
        ><audio :src="audio" controls aria-label="回听原音"></audio>
        <p>原始转写：{{ original || '未识别出文字' }}</p>
        <label>人工核对文本<textarea v-model="edited" maxlength="2000" @input="noteEdit" /></label>
        <button type="button" :disabled="!edited.trim() || edited.length > 2000" @click="confirm">
          确认并带入观察草稿
        </button>
        <p v-if="confirmedBy">已由 {{ confirmedBy }} 核对</p>
        <button type="button" @click="clear">清除本次录音和转写</button>
      </template>
    </div>
  </section>
</template>
