<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import { knowledgeApi, type KnowledgeEdition, type SourceImport } from '../../services/knowledge.ts'
import { ApiFailure, failureFeedback } from '../../services/transport.ts'
import { createCommandRetry } from '../../domain/inspection-workbench.ts'
const props = defineProps<{ project: string; csrf: string; previous?: KnowledgeEdition }>()
const emit = defineEmits<{ saved: [string, string]; cancel: []; failure: [unknown] }>()
const previous = props.previous
const form = reactive({
  code: previous?.code ?? '',
  title: previous?.title ?? '',
  edition: '',
  source_reference: previous?.source_reference ?? '',
  rights_reference: previous?.rights_reference ?? '',
  professional_scope: previous?.professional_scope ?? '',
  materials: previous?.materials.join('，') ?? '',
  applicability: previous?.applicability ?? '',
  original_text: previous?.original_text ?? '',
  valid_from: previous?.valid_from ?? '',
  valid_until: previous?.valid_until ?? '',
  reason: '',
})
const spec = [
  { key: 'code', label: '文档稳定编码' },
  { key: 'title', label: '标题' },
  { key: 'edition', label: '新版本标识' },
  { key: 'source_reference', label: '原文来源与定位参考' },
  { key: 'rights_reference', label: '使用授权依据' },
  { key: 'professional_scope', label: '专业范围编码' },
  { key: 'materials', label: '材质范围（逗号分隔）' },
  { key: 'applicability', label: '适用条件与限制' },
  { key: 'valid_from', label: '生效起点（含时区）' },
  { key: 'valid_until', label: '失效时间（可空，含时区）' },
  { key: 'reason', label: '本次编制原因' },
] as const
const initial = JSON.stringify(form),
  busy = ref(false),
  uncertain = ref(false),
  message = ref('')
const dirty = computed(() => JSON.stringify(form) !== initial || uncertain.value)
const controller = new AbortController(),
  retry = createCommandRetry()
onBeforeUnmount(() => controller.abort())
defineExpose({ dirty, busy })
async function loadFile(event: Event) {
  const f = (event.target as HTMLInputElement).files?.[0]
  if (!f) return
  try {
    if (f.size > 524288) throw Error('UTF-8 原文最多 512 KiB。')
    const data = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(
      await f.arrayBuffer(),
    )
    if (!controller.signal.aborted) form.original_text = data
  } catch {
    message.value = '无法读取 UTF-8 文本或文件超过 512 KiB。'
  }
}
async function save() {
  if (busy.value) return
  if (
    spec.some((f) => f.key !== 'valid_until' && !form[f.key].trim()) ||
    !form.original_text.trim()
  ) {
    message.value = '请补全来源、授权、版本和原文。'
    return
  }
  const parseDate = (v: string) => {
    if (!/(Z|[+-]\d{2}:\d{2})$/i.test(v)) throw Error('生效时间须包含时区。')
    return new Date(v).toISOString()
  }
  busy.value = true
  message.value = ''
  try {
    const body: SourceImport = {
      ...form,
      origin: 'source',
      expected_revision: previous?.revision ?? null,
      materials: [
        ...new Set(
          form.materials
            .split(/[,，]/)
            .map((s) => s.trim())
            .filter(Boolean),
        ),
      ],
      valid_from: parseDate(form.valid_from.trim()),
      valid_until: form.valid_until.trim() ? parseDate(form.valid_until.trim()) : null,
    }
    const r = await knowledgeApi.importSource(
      props.project,
      body,
      props.csrf,
      retry.key('import', form.code, body),
      controller.signal,
    )
    if (!controller.signal.aborted) {
      uncertain.value = false
      emit('saved', r.document_id, r.version)
    }
  } catch (e) {
    if (controller.signal.aborted) return
    if (e instanceof ApiFailure && e.status && e.status < 500) {
      retry.clear()
      uncertain.value = false
    } else if (e instanceof ApiFailure) uncertain.value = true
    message.value =
      e instanceof ApiFailure
        ? failureFeedback(e).message
        : e instanceof Error
          ? e.message
          : '导入失败'
    emit('failure', e)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <form @submit.prevent="save">
    <h2>{{ previous ? '编制新版本' : '导入知识原文' }}</h2>
    <fieldset :disabled="busy || uncertain">
      <label v-for="f in spec" :key="f.key"
        >{{ f.label
        }}<input
          v-model="form[f.key]"
          :readonly="f.key === 'code' && !!previous"
          :required="f.key !== 'valid_until'"
      /></label>
      <label
        >从 UTF-8 文本载入<input type="file" accept=".txt,text/plain" @change="loadFile"
      /></label>
      <label
        >原文（换页符保留原页边界）<textarea v-model="form.original_text" rows="10" required />
      </label>
    </fieldset>
    <p role="status">{{ message }}</p>
    <button type="submit" :disabled="busy">
      {{ uncertain ? '使用原请求重试' : '保存为新草稿' }}
    </button>
    <button type="button" :disabled="busy" @click="emit('cancel')">取消编辑</button>
  </form>
</template>
<style scoped>
fieldset {
  display: grid;
  gap: 12px;
  border: 1px solid var(--ct-border);
  padding: 16px;
  min-width: 0;
}
label {
  display: grid;
  gap: 4px;
}
input,
textarea {
  width: 100%;
  box-sizing: border-box;
}
button {
  margin: 8px 8px 0 0;
}
</style>
