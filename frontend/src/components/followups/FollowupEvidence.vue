<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { createConditionPreviews } from '../../domain/condition-preview.ts'
import { readEvidencePreview } from '../../services/evidence-preview.ts'
import { failureFeedback } from '../../services/transport.ts'
import type { Comparison } from '../../services/followups.ts'

const props = defineProps<{ label: string; value: Comparison; csrf: string; scope: string }>()
const emit = defineEmits<{ restricted: [unknown] }>()
const selected = ref('')
const file = computed(() => props.value.files.find((f) => f.file_id === selected.value))
const previews = createConditionPreviews()
watch(
  () => [props.scope, props.value.source.snapshot_id],
  () => {
    previews.clear(props.scope)
    selected.value = props.value.files[0]?.file_id ?? ''
  },
  { immediate: true, flush: 'sync' },
)
onBeforeUnmount(() => previews.clear())
const roles: Record<string, string> = { overall: '全景', detail: '细部', context: '环境' }
const sources: Record<string, string> = {
  generated_fixture: '生成测试图',
  user_provided: '用户提供',
  field_record: '现场记录',
}
const date = (s: string | null) => (s ? new Date(s).toLocaleString('zh-CN') : '未知')
function preview() {
  const f = file.value
  if (f)
    void previews.load(
      props.scope,
      f.file_id,
      (s) => readEvidencePreview(props.value.project_id, f, props.csrf, s),
      (e) => emit('restricted', e),
    )
}
</script>
<template>
  <section class="evidence">
    <h3>{{ label }}</h3>
    <p>观察时间 {{ date(value.observed_at) }}</p>
    <p>{{ value.description }}</p>
    <p>记录限制：{{ value.limitations }}</p>
    <small
      >观察 {{ value.source.observation_id }} · v{{ value.source.observation_version }} · 快照
      {{ value.source.snapshot_id }}</small
    >
    <label
      >对照图片<select v-model="selected">
        <option v-for="f in value.files" :key="f.file_id" :value="f.file_id">
          {{ roles[f.role] ?? f.role }} · {{ f.file_id.slice(0, 8) }}
        </option>
      </select></label
    >
    <template v-if="file">
      <p>
        拍摄时间 {{ date(file.captured_at) }}（{{
          { exif: 'EXIF', manual: '人工记录', unknown: '来源未知' }[file.capture_time_source]
        }}）
      </p>
      <p>
        影像来源：{{ sources[file.source_kind] ?? '来源待核' }}。标尺：{{
          { present: '画面中有标尺，标定未知', absent: '无标尺', unknown: '未知' }[file.scale]
        }}。
      </p>
      <button
        type="button"
        :disabled="!csrf || previews.state[file.file_id]?.pending"
        @click="preview"
      >
        读取受控原图
      </button>
      <p v-if="previews.state[file.file_id]?.error" role="alert">
        {{ failureFeedback(previews.state[file.file_id]?.error).message }}
      </p>
      <img
        v-if="previews.state[file.file_id]?.url"
        :src="previews.state[file.file_id]?.url"
        :alt="label + ' ' + (roles[file.role] ?? file.role)"
      />
    </template>
    <details v-if="value.annotations.length">
      <summary>快照内标注（{{ value.annotations.length }}）</summary>
      <p v-for="a in value.annotations" :key="a.annotation_id + ':' + a.version">
        标注 {{ a.annotation_id }} · v{{ a.version }} · 坐标空间 {{ a.coordinate_space_id }}
      </p>
    </details>
    <p v-else>此快照没有绑定标注。</p>
  </section>
</template>
<style scoped>
.evidence {
  min-width: 0;
  overflow-wrap: anywhere;
  border: 1px solid var(--ct-border);
  border-radius: 8px;
  padding: 16px;
}
.evidence h3 {
  margin-top: 0;
}
.evidence label {
  display: grid;
  gap: 5px;
  margin-top: 12px;
}
.evidence img {
  display: block;
  max-width: 100%;
  max-height: 440px;
  object-fit: contain;
  margin-top: 8px;
}
.evidence small {
  color: var(--ct-muted);
}
</style>
