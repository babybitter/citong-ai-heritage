<script setup lang="ts">
import type { SourceRecord } from '../../domain/conditions.ts'
import { timeText } from '../../domain/conditions.ts'
import { failureFeedback } from '../../services/transport.ts'
import type { ApiFailure } from '../../services/transport.ts'
import ObservationOpinions from './ObservationOpinions.vue'
defineProps<{
  source: SourceRecord
  previews: Record<string, { url?: string; pending: boolean; error?: unknown }>
  disabled: boolean
  projectId: string
  scopeKey: string
}>()
defineEmits<{
  preview: [source: SourceRecord, index: number]
  restricted: [error: ApiFailure]
}>()
const roles = { overall: '全景', context: '环境与邻接', detail: '细部' }
const origins = {
  generated_fixture: '合成测试影像',
  user_provided: '用户提供',
  field_record: '现场记录',
}
const fileKey = (file: { file_id: string; capture_id: string }) =>
  file.file_id + ':' + file.capture_id
</script>

<template>
  <article class="observation-panel">
    <header>
      <h4>
        {{ source.observation?.code || '精确观察引用' }} · v{{
          source.candidate.observation_version
        }}
      </h4>
      <p class="meta">
        {{ source.candidate.origin_kind === 'human' ? '人工记录候选' : '模型候选' }} ·
        {{ source.link.relation_state === 'active' ? '该关系版本为关联状态' : '该关系版本已解除' }}
      </p>
    </header>
    <template v-if="source.observation">
      <p v-if="source.observation.source_kind === 'design_fixture'" class="fixture">
        SIM 工程样例，不是现场结论。
      </p>
      <dl>
        <dt>观察时间</dt>
        <dd>{{ timeText(source.observation.observed_at, source.observation.time_certainty) }}</dd>
        <dt>本版记录时间</dt>
        <dd>{{ timeText(source.observation.created_at) }}</dd>
        <dt>观察说明</dt>
        <dd>{{ source.observation.description }}</dd>
        <dt>观察限制</dt>
        <dd>{{ source.observation.limitations }}</dd>
        <dt>本版理由</dt>
        <dd>{{ source.observation.reason }}</dd>
        <dt>记录账号</dt>
        <dd class="identifier">{{ source.observation.author_account_id }}</dd>
        <dt>影像缺项</dt>
        <dd>
          {{
            source.observation.missing_roles.length
              ? source.observation.missing_roles.map((role) => roles[role]).join('、')
              : '全景、环境与邻接、细部影像均已绑定；影像齐备不代表专业确认。'
          }}
        </dd>
      </dl>
      <details>
        <summary>精确来源与版本</summary>
        <p class="identifier">
          观察：{{ source.candidate.observation_id }} / v{{ source.candidate.observation_version }}
        </p>
        <p class="identifier">
          点位：{{ source.candidate.point_id }} / v{{ source.candidate.point_version }}
        </p>
        <p class="identifier">关联：{{ source.link.link_id }} / v{{ source.link.version }}</p>
        <p class="identifier">证据快照：{{ source.observation.snapshot_id || '尚未绑定' }}</p>
        <p class="identifier">快照摘要：{{ source.observation.manifest_sha256 || '无' }}</p>
      </details>
      <ObservationOpinions
        :observation="source.observation"
        :project-id="projectId"
        :scope-key="scopeKey"
        :disabled="disabled"
        @restricted="$emit('restricted', $event)"
      />
      <section v-for="(file, index) in source.observation.files" :key="fileKey(file)" class="photo">
        <h5>{{ roles[file.role] }} · {{ origins[file.source_kind] }}</h5>
        <p>
          采集时间：{{ timeText(file.captured_at, file.time_certainty)
          }}<span v-if="file.captured_at">
            ·
            {{
              file.capture_time_source === 'exif'
                ? 'EXIF'
                : file.capture_time_source === 'manual'
                  ? '人工记录'
                  : '来源未知'
            }}</span
          >
        </p>
        <p class="meta">上传时间：暂无可读取记录。本版记录时间不代替照片上传时间。</p>
        <img
          v-if="previews[fileKey(file)]?.url"
          :src="previews[fileKey(file)].url"
          :alt="`${roles[file.role]}原图，观察${source.observation.code}`"
        />
        <button
          v-else
          type="button"
          :disabled="disabled || previews[fileKey(file)]?.pending"
          @click="$emit('preview', source, index)"
        >
          {{ previews[fileKey(file)]?.pending ? '正在核验原图…' : '查看受控原图' }}
        </button>
        <p v-if="previews[fileKey(file)]?.error" role="alert">
          {{ failureFeedback(previews[fileKey(file)].error).message }}
        </p>
        <p class="meta identifier">文件 {{ file.file_id }}</p>
      </section>
      <p v-if="!source.observation.files.length" class="meta">该精确观察版本没有已绑定影像。</p>
    </template>
    <p v-else>候选保留了观察引用，但没有可用的巡检执行绑定，当前无法读取观察正文与原图。</p>
  </article>
</template>

<style scoped>
.observation-panel {
  padding: 20px;
  border: 1px solid var(--ct-border);
  border-radius: 12px;
  background: var(--ct-surface);
  min-width: 0;
  overflow-wrap: anywhere;
}
h4 {
  margin: 0;
  font-size: 17px;
}
h5 {
  margin: 0 0 8px;
  font-size: 15px;
}
p {
  margin: 8px 0;
}
.meta,
dt {
  color: var(--ct-muted);
  font-size: 13px;
}
.identifier {
  overflow-wrap: anywhere;
  font-family: ui-monospace, monospace;
  font-size: 12px;
}
dl {
  margin: 16px 0;
}
dt {
  margin-top: 12px;
}
dd {
  margin: 2px 0 0;
  white-space: pre-wrap;
}
.fixture {
  border-left: 3px solid var(--ct-brand);
  padding-left: 10px;
}
.photo {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid var(--ct-border);
}
.photo img {
  width: 100%;
  max-height: 480px;
  object-fit: contain;
  background: var(--ct-background);
}
summary {
  min-height: 44px;
  cursor: pointer;
  padding: 8px 0;
}
</style>
