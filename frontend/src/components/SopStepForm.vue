<script setup lang="ts">
import { computed, ref } from 'vue'
import type { SopDefinition } from '../services/sop-templates.ts'
import {
  evidenceNames,
  facts,
  outcomes,
  roleNames,
  stepNames,
  values,
} from '../domain/sop-labels.ts'

const props = defineProps<{ draft: SopDefinition }>()
const selectedIndex = ref(0)
const step = computed(() => props.draft.steps[selectedIndex.value])
const factValues = {
  access: ['available', 'unreachable'],
  evidence: ['complete', 'missing'],
  decision: ['confirmed', 'supplement', 'escalate'],
  trend: ['persistent', 'uncertain', 'stable'],
  feedback: ['received', 'missing'],
}
</script>

<template>
  <section class="step-form" aria-label="模板步骤表单">
    <label>模板名称<input v-model="draft.name" maxlength="2000" required /></label>
    <label
      >适用范围<textarea v-model="draft.applicable_scope" rows="2" maxlength="2000" required />
    </label>
    <label>专业范围代码<input v-model="draft.professional_scope" maxlength="128" required /></label>
    <label>
      选择步骤
      <select v-model="selectedIndex" aria-label="选择步骤">
        <option v-for="(item, index) in draft.steps" :key="item.id" :value="index">
          {{ index + 1 }} · {{ item.title }}（{{ item.id }}）
        </option>
      </select>
    </label>
    <fieldset v-if="step" :key="step.id">
      <legend>{{ stepNames[step.kind] }} · {{ step.id }}</legend>
      <label>步骤名称<input v-model="step.title" maxlength="2000" required /></label>
      <label>
        责任角色
        <select
          v-model="step.owner"
          aria-label="责任角色"
          :disabled="step.kind === 'expert_review' || step.kind === 'check'"
        >
          <option
            v-for="(name, role) in roleNames"
            :key="role"
            :value="role"
            :disabled="role === 'system' && step.kind !== 'check'"
          >
            {{ name }}
          </option>
        </select>
      </label>
      <label
        >办理时限（小时）<input
          v-model.number="step.deadline_hours"
          type="number"
          min="1"
          max="8760"
          step="1"
          required
      /></label>
      <label
        >完成条件<textarea v-model="step.completion" rows="2" maxlength="2000" required />
      </label>
      <fieldset class="evidence">
        <legend>所需证据</legend>
        <label v-for="(name, key) in evidenceNames" :key="key">
          <input
            v-model="step.required_evidence"
            type="checkbox"
            :value="key"
            :disabled="step.kind === 'expert_review' && key === 'review_decision'"
          />
          {{ name }}
        </label>
      </fieldset>
      <label
        >例外处置<textarea v-model="step.exception" rows="2" maxlength="2000" required />
      </label>
      <fieldset v-for="(edge, index) in step.edges" :key="index" class="edge">
        <legend>{{ edge.when ? '条件出口' : '默认出口' }}</legend>
        <template v-if="edge.when">
          <span>{{ facts[edge.when.fact] }}</span>
          <label
            >比较方式<select v-model="edge.when.op">
              <option value="eq">为</option>
              <option value="ne">不为</option>
            </select></label
          >
          <label
            >条件取值<select v-model="edge.when.value">
              <option v-for="value in factValues[edge.when.fact]" :key="value" :value="value">
                {{ values[value] }}
              </option>
            </select></label
          >
        </template>
        <label
          >目标步骤<select v-model="edge.target">
            <option v-for="target in draft.steps" :key="target.id" :value="target.id">
              {{ target.title }}（{{ target.id }}）
            </option>
          </select></label
        >
      </fieldset>
      <template v-if="step.outcome">
        <p>终点类型 · {{ outcomes[step.outcome] }}</p>
        <label v-if="step.outcome === 'returned' || step.outcome === 'blocked'"
          >恢复入口
          <select v-model="step.resume_at">
            <option :value="null">无恢复入口</option>
            <option
              v-for="target in draft.steps.filter((item) => item.kind !== 'end')"
              :key="target.id"
              :value="target.id"
            >
              {{ target.title }}（{{ target.id }}）
            </option>
          </select>
        </label>
      </template>
    </fieldset>
  </section>
</template>

<style scoped>
.step-form,
.step-form fieldset,
.step-form label {
  display: grid;
  gap: 0.45rem;
}
.step-form {
  gap: 0.8rem;
}
.step-form fieldset,
.step-form select {
  min-width: 0;
  max-width: 100%;
}
.step-form input,
.step-form textarea,
.step-form select {
  font: inherit;
}
.step-form .evidence {
  display: flex;
  flex-wrap: wrap;
  gap: 0.6rem 1rem;
}
.evidence label {
  display: inline-flex;
  align-items: center;
}
.edge {
  background: var(--ct-surface);
}
</style>
