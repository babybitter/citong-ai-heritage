<script setup lang="ts">
import { computed, reactive, ref, shallowRef, watch } from 'vue'
import FormField from '../shared/FormField.vue'
import FormActions from '../shared/FormActions.vue'
import StatusTag from '../shared/StatusTag.vue'
import type { Asset, AssetImport, AssetKind, ImportAssets } from '../../services/assets.ts'
import { allowedChildren, kindLabels, fieldLabels } from '../../services/assets.ts'
import { ERROR_CATALOG } from '../../services/contract-runtime.ts'
import { createAssetPayload, newAssetForm, validateAssetForm } from '../../domain/archive-forms.ts'

const props = defineProps<{
  parent: Asset | null
  pending: boolean
  locked: boolean
  result: AssetImport | null
}>()
const emit = defineEmits<{ submit: [input: ImportAssets]; cancel: [] }>()
const common = reactive({ source: '', reason: '' })
const errors = ref<Record<string, string>>({})
const rows = ref([
  { number: 1, ...newAssetForm(props.parent ? allowedChildren[props.parent.kind][0] : 'site') },
])
let nextNumber = 2
const kinds = computed<readonly AssetKind[]>(() =>
  props.parent ? allowedChildren[props.parent.kind] : ['site'],
)
const results = shallowRef(new Map<number, AssetImport['rows'][number]>())
watch(
  () => props.result,
  (result) => {
    if (result)
      results.value = new Map([
        ...results.value,
        ...result.rows.map((row) => [row.row_number, row] as const),
      ])
  },
  { immediate: true },
)
const pendingRows = computed(() =>
  rows.value.filter((row) => !results.value.get(row.number)?.result),
)
function addRow() {
  if (rows.value.length >= 100 || props.result) return
  rows.value.push({ number: nextNumber++, ...newAssetForm(kinds.value[0]) })
}
function error(number: number, field: string) {
  const local = errors.value[`${number}:${field}`]
  if (local) return local
  const result = results.value.get(number)
  return result?.error?.fields.includes(field) ? ERROR_CATALOG[result.error.code].message : ''
}
function submit() {
  const failures: Record<string, string> = {}
  const prepared = pendingRows.value.map((row) => {
    const form = { ...row, source: common.source, reason: common.reason }
    for (const [field, message] of Object.entries(validateAssetForm(form, props.parent)))
      failures[`${row.number}:${field}`] = message
    return { row_number: row.number, data: createAssetPayload(form, props.parent) }
  })
  errors.value = failures
  if (!Object.keys(failures).length && prepared.length)
    emit('submit', { rows: prepared, reason: common.reason.trim() })
}
function downloadTemplate() {
  const csv =
    '\uFEFF稳定编码,名称,位置说明,复拍要求\r\nDEMO-POINT-001,示例观察点,请填写现场可辨认的参照位置,请填写拍摄方向和取景要求\r\n'
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = '古建档案填写参考.csv'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 0)
}
</script>

<template>
  <form class="ct-import" @submit.prevent="submit" novalidate>
    <header class="ct-import-heading">
      <div>
        <h2>批量建档</h2>
        <p>
          所属对象：<strong>{{ parent?.name ?? '项目根目录' }}</strong
          >。逐行填写并核对，每次最多 100 行。
        </p>
      </div>
      <button type="button" @click="downloadTemplate">下载填写参考</button>
    </header>
    <p class="ct-import-note">所有新档案先保存为草稿。成功行保留，错误行可直接修正后单独提交。</p>
    <fieldset :disabled="pending || locked">
      <FormField
        id="import-source"
        label="本批资料来源"
        required
        :error="errors[`${pendingRows[0]?.number}:source_reference`]"
      >
        <template #default="{ controlAttrs }"
          ><input v-model="common.source" v-bind="controlAttrs" maxlength="256"
        /></template>
      </FormField>
      <FormField
        id="import-reason"
        label="本批建档说明"
        required
        :error="errors[`${pendingRows[0]?.number}:reason`]"
      >
        <template #default="{ controlAttrs }">
          <textarea v-model="common.reason" v-bind="controlAttrs" rows="2" maxlength="2000" />
        </template>
      </FormField>
      <section
        v-for="row in rows"
        :id="`import-row-${row.number}`"
        :key="row.number"
        class="ct-import-row"
        :class="{ 'ct-import-row--error': results.get(row.number)?.error }"
        :aria-labelledby="`import-row-${row.number}-title`"
      >
        <div class="ct-import-row-heading">
          <h3 :id="`import-row-${row.number}-title`">第 {{ row.number }} 行</h3>
          <StatusTag v-if="results.get(row.number)?.result" label="已保存" tone="success" />
          <StatusTag v-else-if="results.get(row.number)?.error" label="请修正" tone="error" />
          <button
            v-if="!result && rows.length > 1"
            type="button"
            @click="rows = rows.filter((item) => item.number !== row.number)"
            :aria-label="`移除第${row.number}行`"
          >
            移除
          </button>
        </div>
        <p v-if="results.get(row.number)?.result" class="ct-import-saved">
          {{ row.name }} · {{ row.code }} 已保存，不会随修正重复创建。
        </p>
        <template v-else>
          <p v-if="results.get(row.number)?.error" role="alert" class="ct-import-error">
            {{ ERROR_CATALOG[results.get(row.number)!.error!.code].message }}
            <span v-if="results.get(row.number)!.error!.fields.length"
              >请核对：{{
                results
                  .get(row.number)!
                  .error!.fields.map((field) => fieldLabels[field])
                  .join('、')
              }}。</span
            >
          </p>
          <div class="ct-import-grid">
            <FormField
              :id="`row-${row.number}-kind`"
              label="类型"
              required
              :error="error(row.number, 'kind')"
              ><template #default="{ controlAttrs }"
                ><select v-model="row.kind" v-bind="controlAttrs">
                  <option v-for="kind in kinds" :key="kind" :value="kind">
                    {{ kindLabels[kind] }}
                  </option>
                </select></template
              ></FormField
            >
            <FormField
              :id="`row-${row.number}-code`"
              label="稳定编码"
              required
              :error="error(row.number, 'code')"
              ><template #default="{ controlAttrs }"
                ><input
                  v-model="row.code"
                  v-bind="controlAttrs"
                  maxlength="64"
                  autocomplete="off" /></template
            ></FormField>
            <FormField
              :id="`row-${row.number}-name`"
              label="名称"
              required
              :error="error(row.number, 'name')"
              ><template #default="{ controlAttrs }"
                ><input
                  v-model="row.name"
                  v-bind="controlAttrs"
                  maxlength="200"
                  autocomplete="off" /></template
            ></FormField>
          </div>
          <div class="ct-import-notes">
            <FormField
              :id="`row-${row.number}-location`"
              label="位置说明"
              :error="error(row.number, 'location_description')"
              ><template #default="{ controlAttrs }">
                <textarea
                  v-model="row.location"
                  v-bind="controlAttrs"
                  rows="2"
                  maxlength="2000"
                /></template
            ></FormField>
            <FormField
              :id="`row-${row.number}-recapture`"
              label="复拍要求"
              :error="error(row.number, 'recapture_requirements')"
              ><template #default="{ controlAttrs }">
                <textarea
                  v-model="row.recapture"
                  v-bind="controlAttrs"
                  rows="2"
                  maxlength="2000"
                /></template
            ></FormField>
          </div>
        </template>
      </section>
      <button v-if="!result && rows.length < 100" type="button" class="ct-add-row" @click="addRow">
        ＋ 添加一行
      </button>
    </fieldset>
    <p v-if="result" role="status">
      本次保存 {{ result.succeeded_count }} 行，需修正 {{ result.failed_count }} 行。
    </p>
    <FormActions
      v-if="pendingRows.length"
      :pending="pending"
      :disabled="locked"
      :submit-label="result ? '提交已修正的错误行' : '保存本批草稿'"
      @cancel="emit('cancel')"
    />
    <button v-else type="button" class="ct-primary-button" @click="emit('cancel')">
      完成并返回档案
    </button>
  </form>
</template>

<style scoped>
fieldset {
  margin: 0;
  padding: 0;
  border: 0;
  min-width: 0;
}
h2 {
  margin: 0 0 6px;
  font-size: 20px;
}
h3 {
  margin: 0;
  font-size: 16px;
}
.ct-import-heading,
.ct-import-row-heading {
  display: flex;
  gap: 16px;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
}
.ct-import-heading p,
.ct-import-note,
.ct-import-saved {
  color: var(--ct-muted);
  font-size: 14px;
}
.ct-import-note {
  padding: 12px 16px;
  background: var(--el-color-primary-light-9);
  border-radius: 8px;
}
.ct-import-row {
  margin: 20px 0;
  padding: 20px;
  border: 1px solid var(--ct-border);
  border-radius: 12px;
}
.ct-import-row--error {
  border-color: var(--ct-error);
}
.ct-import-row-heading {
  margin-bottom: 16px;
}
.ct-import-grid {
  display: grid;
  grid-template-columns: 140px 1fr 1.4fr;
  gap: 16px;
}
.ct-import-notes {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
.ct-import-error {
  color: var(--ct-error);
  font-size: 14px;
}
.ct-add-row {
  width: 100%;
  border-style: dashed;
  margin-bottom: 24px;
}
@media (max-width: 800px) {
  .ct-import-grid,
  .ct-import-notes {
    grid-template-columns: 1fr;
    gap: 0;
  }
  .ct-import-row {
    padding: 16px;
  }
}
</style>
