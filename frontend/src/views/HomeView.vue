<script setup lang="ts">
import { ref } from 'vue'
import { ElButton } from 'element-plus'
import 'element-plus/es/components/button/style/css'
import { workspace } from '../state/workspace.ts'
import { refreshWorkspace } from '../router.ts'
import assistantImage from '../assets/brand/ct-ip-master-v02.png'
import PersonalWork from '../components/PersonalWork.vue'

const showAssistant = ref(true)
function hideAssistant() {
  showAssistant.value = false
}
</script>

<template>
  <div v-if="workspace.state.capabilities && workspace.state.context === 'ready'" class="ct-home">
    <div class="ct-home__heading">
      <RouterLink
        v-if="workspace.state.capabilities.navigation_keys.includes('knowledge')"
        :to="{
          name: 'project-cases',
          params: { projectId: workspace.state.capabilities.project.id },
        }"
        >相似案例与样本</RouterLink
      >
      <div>
        <p class="ct-eyebrow">项目工作空间</p>
        <h1>工作台</h1>
      </div>
      <ElButton :aria-disabled="workspace.state.revalidating || undefined" @click="refreshWorkspace"
        >刷新项目权限</ElButton
      >
    </div>
    <section class="ct-home__welcome" aria-labelledby="welcome-title">
      <div>
        <span class="ct-home__tag">当前项目</span>
        <h2 id="welcome-title">{{ workspace.state.capabilities.project.name }}</h2>
        <p>从一次有据可查的观察开始，持续记录古建的变化。</p>
        <p class="ct-home__scope">项目访问已确认。当前页面仅展示已开放的工作入口。</p>
      </div>
      <div v-if="showAssistant" class="ct-home__assistant">
        <img
          :src="assistantImage"
          width="160"
          height="160"
          alt=""
          loading="lazy"
          decoding="async"
          @error="hideAssistant"
        />
        <button type="button" class="ct-link-button" @click="hideAssistant">隐藏装饰图</button>
      </div>
    </section>
    <section class="ct-home__availability" aria-labelledby="availability-title">
      <div>
        <h2 id="availability-title" class="ct-home__availability-heading">工作入口状态</h2>
        <RouterLink
          v-if="workspace.state.capabilities.navigation_keys.includes('inspections')"
          :to="{
            name: 'project-inspections',
            params: { projectId: workspace.state.capabilities.project.id },
          }"
          >选择任务，进入人工巡检工作台</RouterLink
        >
        <PersonalWork
          v-if="workspace.state.account && !workspace.state.revalidating"
          :key="
            [
              workspace.state.account.id,
              workspace.state.capabilities.project.id,
              workspace.state.capabilities.authorization_version,
            ].join(':')
          "
          :project="workspace.state.capabilities.project.id"
          :csrf="workspace.state.csrf"
        />
      </div>
    </section>
    <section class="ct-home__principles" aria-labelledby="principles-title">
      <h2 id="principles-title">共同的保护原则</h2>
      <div class="ct-home__principle-grid">
        <article>
          <span>01</span>
          <h3>保留观察依据</h3>
          <p>记录位置、现场限制与原始影像，让每次观察可以追溯。</p>
        </article>
        <article>
          <span>02</span>
          <h3>交由专家复核</h3>
          <p>智能分析提供线索，专业判断由具备相应资格与授权的人员形成。</p>
        </article>
        <article>
          <span>03</span>
          <h3>跟踪后续处置</h3>
          <p>补证、复拍与处置保留过程；未检出候选不代表安全。</p>
        </article>
      </div>
    </section>
  </div>
</template>

<style scoped>
.ct-home__heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 24px;
}
.ct-home__heading h1 {
  margin: 4px 0 0;
}
.ct-eyebrow {
  margin: 0;
  color: var(--ct-muted);
  font-size: 13px;
  letter-spacing: 1px;
}
.ct-home__welcome {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 24px;
  padding: 32px;
  background: var(--ct-surface);
  border: 1px solid var(--ct-border);
  border-top: 3px solid var(--ct-brand);
  border-radius: 12px;
}
.ct-home__welcome h2 {
  font-size: 24px;
  line-height: 1.45;
  margin: 12px 0;
  overflow-wrap: anywhere;
}
.ct-home__welcome p {
  max-width: 760px;
  margin: 8px 0;
  color: var(--ct-muted);
}
.ct-home__tag {
  display: inline-block;
  color: var(--ct-brand);
  background: var(--el-color-primary-light-9);
  font-size: 13px;
  padding: 4px 8px;
  border-radius: 4px;
}
.ct-home__scope {
  font-size: 14px;
}
.ct-home__assistant {
  display: flex;
  flex-direction: column;
  align-items: center;
  flex: none;
}
.ct-home__assistant img {
  object-fit: contain;
}
.ct-link-button {
  padding: 4px 8px;
  border: 0;
  background: transparent;
  color: var(--ct-muted);
  font-size: 13px;
  min-height: 44px;
}
.ct-home__availability {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  margin: 24px 0;
  padding: 24px;
  border: 1px solid var(--ct-border);
  background: var(--ct-surface);
  border-radius: 12px;
}
.ct-home__availability h2 {
  font-size: 18px;
  margin: 0 0 8px;
}
.ct-home__availability p {
  margin: 8px 0;
  color: var(--ct-muted);
}
.ct-home__state-mark {
  background: var(--ct-background);
  padding: 4px 12px;
  border-radius: 8px;
  color: var(--ct-muted);
  font-size: 24px;
}
.ct-meta {
  font-size: 13px;
}
.ct-home__principles h2 {
  font-size: 16px;
  margin: 0 0 16px;
}
.ct-home__principle-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}
.ct-home__principle-grid article {
  padding: 24px;
  background: var(--ct-surface);
  border-radius: 12px;
  border: 1px solid var(--ct-border);
}
.ct-home__principle-grid span {
  font-size: 13px;
  color: var(--ct-accent);
  font-weight: 600;
}
.ct-home__principle-grid h3 {
  font-size: 16px;
  margin: 8px 0;
}
.ct-home__principle-grid p {
  font-size: 14px;
  color: var(--ct-muted);
  margin: 0;
}
@media (max-width: 1100px) {
  .ct-home__principle-grid {
    grid-template-columns: 1fr;
  }
  .ct-home__welcome {
    padding: 24px;
  }
}
@media (max-width: 520px) {
  .ct-home__heading {
    flex-wrap: wrap;
    align-items: start;
  }
  .ct-home__welcome {
    padding: 20px;
    display: block;
  }
  .ct-home__welcome h2 {
    font-size: 22px;
  }
  .ct-home__assistant {
    margin-top: 16px;
  }
  .ct-home__availability {
    padding: 20px;
  }
  .ct-home__state-mark {
    display: none;
  }
}
</style>
