import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { router } from './router'
import { useAuth } from './stores/auth'
import { initializeTma } from './env/tma'
import './style.css'

const app = createApp(App)
app.use(createPinia())
await initializeTma()
await useAuth().bootstrap()
app.use(router)
app.mount('#app')
