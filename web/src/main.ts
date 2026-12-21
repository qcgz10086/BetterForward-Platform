import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { router } from './router'
import { useAuth } from './stores/auth'
import { initializeTma } from './env/tma'
import './style.css'

if (/^\/(p|verify|visitor)\//.test(location.pathname)) {
  const {default: Visitor} = await import('./views/VisitorView.vue')
  createApp(Visitor).mount('#app')
} else {
  const telegram = document.createElement('script')
  telegram.src = 'https://telegram.org/js/telegram-web-app.js'
  telegram.async = true
  document.head.appendChild(telegram)
  const app = createApp(App)
  app.use(createPinia())
  await initializeTma()
  await useAuth().bootstrap()
  app.use(router)
  app.mount('#app')
}
