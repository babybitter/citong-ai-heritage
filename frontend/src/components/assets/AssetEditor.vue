<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import FormField from '../shared/FormField.vue'
import FormActions from '../shared/FormActions.vue'
import type { Asset, AssetKind } from '../../services/assets.ts'
import { allowedChildren, kindLabels } from '../../services/assets.ts'
import { newAssetForm, reviseAssetForm, validateAssetForm } from '../../domain/archive-forms.ts'
import type { AssetForm } from '../../domain/archive-forms.ts'

const props = defineProps<{
  asset: Asset | null
  parent: Asset | null
  initialKind?: AssetKind
  initialStatus?: 'inactive'
  pending: boolean
  locked: boolean
  serverFields: readonly string[]
  serverMessage?: string
}>()
const emit = defineEmits<{ submit: [form: AssetForm]; cancel: [] }>()
const form = reactive<AssetForm>(newAssetForm())
const errors = ref<Record<string, string>>({})
watch(
  () => [props.asset, props.parent, props.initialKind] as const,
  () => {
    Object.assign(
      form,
      props.asset
        ? reviseAssetForm(props.asset)
        : newAssetForm(
            props.initialKind ?? (props.parent ? allowedChildren[props.parent.kind][0] : 'site'),
          ),
    )
    if (props.initialStatus) form.status = props.initialStatus
    errors.value = {}
  },
  { immediate: true },
)
function error(field: string) {
  return (
    errors.value[field] ||
    (props.serverFields.includes(field) ? props.serverMessage || '请核对这项内容。' : '')
  )
}
function submit() {
  errors.value = validateAssetForm(form, props.parent, !!props.asset)
  if (!Object.keys(errors.value).length) emit('submit', { ...form })
}
</script>

<template>
  <form class="ct-asset-editor" @submit.prevent="submit" novalidate>
    <div class="ct-editor-intro">
      <h2>{{ asset ? '修改档案' : parent ? '新增下级档案' : '建立古建档案' }}</h2>
      <p>
        所属对象：<strong>{{ parent?.name ?? '项目根目录' }}</strong>
      </p>
      <p v-if="asset?.status === 'active'">
        修改后先保存为草稿；重新启用须取得对应版本的专业及用途确认。
      </p>
      <p v-else>先保存可追溯的草稿。记录资料来源，不把未确认的位置或复拍要求视为已核验事实。</p>
    </div>
    <fieldset :disabled="pending || locked">
      <div class="ct-editor-grid">
        <FormField id="asset-kind" label="对象类型" required :error="error('kind')">
          <template #default="{ controlAttrs }">
            <select v-model="form.kind" v-bind="controlAttrs" :disabled="!!asset">
              <option
                v-for="kind in parent ? allowedChildren[parent.kind] : (['site'] as const)"
                :key="kind"
                :value="kind"
              >
                {{ kindLabels[kind] }}
              </option>
            </select>
          </template>
        </FormField>
        <FormField
          id="asset-code"
          label="稳定编码"
          required
          :error="error('code')"
          help="编码建立后不再更改或重复使用。"
        >
          <template #default="{ controlAttrs }"
            ><input
              v-model="form.code"
              v-bind="controlAttrs"
              :readonly="!!asset"
              maxlength="64"
              autocomplete="off"
              placeholder="例如 DEMO-POINT-001"
          /></template>
        </FormField>
      </div>
      <FormField id="asset-name" label="名称" required :error="error('name')">
        <template #default="{ controlAttrs }"
          ><input
            v-model="form.name"
            v-bind="controlAttrs"
            maxlength="200"
            autocomplete="off"
            placeholder="填写便于现场识别的名称"
        /></template>
      </FormField>
      <FormField
        id="asset-location"
        label="位置说明"
        :error="error('location_description')"
        help="描述方位与可见参照物，暂不明确时可留空。"
      >
        <template #default="{ controlAttrs }">
          <textarea v-model="form.location" v-bind="controlAttrs" rows="3" maxlength="2000" />
        </template>
      </FormField>
      <FormField
        id="asset-recapture"
        label="复拍要求"
        :error="error('recapture_requirements')"
        help="描述取景范围、拍摄方向与可比条件；不可到达时不要求冒险接近。"
      >
        <template #default="{ controlAttrs }">
          <textarea v-model="form.recapture" v-bind="controlAttrs" rows="3" maxlength="2000" />
        </template>
      </FormField>
      <FormField id="asset-source" label="资料来源" required :error="error('source_reference')">
        <template #default="{ controlAttrs }"
          ><input
            v-model="form.source"
            v-bind="controlAttrs"
            maxlength="256"
            placeholder="填写资料名称、编号或来源说明"
        /></template>
      </FormField>
      <FormField v-if="asset" id="asset-status" label="保存状态" required :error="error('status')">
        <template #default="{ controlAttrs }"
          ><select v-model="form.status" v-bind="controlAttrs">
            <option value="draft">草稿</option>
            <option value="inactive">停用</option>
            <option value="archived">归档</option>
          </select></template
        >
      </FormField>
      <FormField
        id="asset-reason"
        :label="asset ? '修改说明' : '建档说明'"
        required
        :error="error('reason')"
      >
        <template #default="{ controlAttrs }">
          <textarea
            v-model="form.reason"
            v-bind="controlAttrs"
            rows="2"
            maxlength="2000"
            placeholder="说明本次建档或修改的依据"
          />
        </template>
      </FormField>
      <p v-if="error('parent_id') || error('parent_version')" role="alert" class="ct-form-error">
        {{ error('parent_id') || error('parent_version') }}
      </p>
    </fieldset>
    <FormActions
      :pending="pending"
      :disabled="locked"
      :submit-label="asset ? '保存新版本' : '保存草稿'"
      @cancel="emit('cancel')"
    />
  </form>
</template>

<style scoped>
fieldset {
  border: 0;
  padding: 0;
  margin: 0;
  min-width: 0;
}
h2 {
  font-size: 20px;
  margin: 0 0 8px;
}
.ct-editor-intro {
  margin-bottom: 24px;
}
.ct-editor-intro p {
  margin: 6px 0;
  color: var(--ct-muted);
  font-size: 14px;
}
.ct-editor-grid {
  display: grid;
  grid-template-columns: 1fr 2fr;
  gap: 20px;
}
.ct-form-error {
  color: var(--ct-error);
}
textarea {
  resize: vertical;
}
@media (max-width: 700px) {
  .ct-editor-grid {
    grid-template-columns: 1fr;
    gap: 0;
  }
}
</style>
