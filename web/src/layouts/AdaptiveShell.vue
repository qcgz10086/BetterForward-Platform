<script setup lang="ts">
import { onMounted, onUnmounted, watch } from 'vue'
import { useWorkspace } from '../stores/workspace'
import { Users, Ticket, Settings } from 'lucide-vue-next'
import { useRoute } from 'vue-router'
import { isTMA } from '../env/tma'
import { useAuth } from '../stores/auth'
import WebSidebarLayout from './WebSidebarLayout.vue'
import TmaMobileLayout from './TmaMobileLayout.vue'
const adminTabs = [
  { path: 'users', label: '用户管理', icon: Users },
  { path: 'invites', label: '邀请码', icon: Ticket },
  { path: 'system', label: '系统设置与导入', icon: Settings },
]
const route = useRoute()
const auth = useAuth()
const workspace = useWorkspace()
watch(
  () => route.path,
  () => {
    if (!auth.user) return workspace.clear()
    if (route.name === 'bot-detail') workspace.current = Number(route.params.id)
    void workspace.reload()
  },
  { immediate: true },
)
function refreshBadges() {
  if (!auth.user || document.hidden || workspace.busy || !workspace.pending) return
  // 收件箱已单独同步当前机器人，切回控制台时只补查其他待回复数量。
  const inbox = route.name === 'bot-detail' && (!route.query.tab || route.query.tab === 'inbox')
  const current = inbox ? Number(route.params.id) : undefined
  if (workspace.bots.some(bot => bot.id !== current && bot.stats?.pending)) void workspace.reload()
}
onMounted(() => {
  document.addEventListener('visibilitychange', refreshBadges)
  window.addEventListener('focus', refreshBadges)
})
onUnmounted(() => {
  document.removeEventListener('visibilitychange', refreshBadges)
  window.removeEventListener('focus', refreshBadges)
  workspace.clear()
})
</script>
<template>
  <slot v-if="route.path === '/login'" />
  <component v-else :is="isTMA ? TmaMobileLayout : WebSidebarLayout">
    <div
      v-if="!auth.config.telegram_https_configured && ['/', '/bots/new', '/admin/system'].includes(route.path)"
      class="notice mb"
      role="status"
    >
      <strong>接入 Telegram 需要公网 HTTPS。</strong>
      <template v-if="auth.user?.role === 'admin'">
        请自行配置 HTTPS 反向代理，将整个站点转发到平台的 HTTP 端口。在部署配置中填写
        <code>PUBLIC_BASE_URL=https://bot.example.com</code>（换成自己的域名），重建平台容器后刷新页面。
      </template>
      <template v-else>请联系平台管理员配置 HTTPS 反向代理，再接入机器人。</template>
    </div>
    <RouterLink
      v-if="route.path === '/bots/new' && !route.query.resume && !auth.config.telegram_https_configured"
      class="btn"
      to="/"
      >返回我的机器人</RouterLink
    >
    <div v-else-if="route.meta.admin" class="panel admin-content max-w-6xl mx-auto">
      <nav class="tabs !mb-5 !border-b !border-slate-200 dark:!border-slate-800 !pb-3" aria-label="平台治理">
        <RouterLink v-for="tab in adminTabs" :key="tab.path" :to="'/admin/' + tab.path" active-class="active"
          ><component :is="tab.icon" :size="14" />{{ tab.label }}</RouterLink
        >
      </nav>
      <div :key="route.path" class="animate-panel"><slot /></div>
    </div>
    <slot v-else />
  </component>
</template>
<style scoped>
code {
  overflow-wrap: anywhere;
}
</style>
