import { createApp } from 'vue'
import ComponentLab from './ComponentLab.vue'
import '../styles/tokens.css'
import '../styles/base.css'

if (import.meta.env.DEV) createApp(ComponentLab).mount('#app')
