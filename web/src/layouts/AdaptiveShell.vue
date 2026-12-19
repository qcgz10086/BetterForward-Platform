<script setup lang="ts">
import { useRoute } from 'vue-router'
import { isTMA } from '../env/tma'
import { useAuth } from '../stores/auth'
import WebSidebarLayout from './WebSidebarLayout.vue'
import TmaMobileLayout from './TmaMobileLayout.vue'
const route = useRoute()
const auth = useAuth()
</script>
<template>
  <slot v-if="route.path === '/login'" />
  <component v-else :is="isTMA ? TmaMobileLayout : WebSidebarLayout">
    <div v-if="!auth.config.telegram_https_configured && ['/', '/bots/new', '/admin/system'].includes(route.path)"
         class="notice mb" role="status">
      <strong>接入 Telegram 需要公网 HTTPS。</strong>
      <template v-if="auth.user?.role === 'admin'">
        请自行配置 HTTPS 反向代理，将整个站点转发到平台的 HTTP 端口。在部署配置中填写
        <code>PUBLIC_BASE_URL=https://bot.example.com</code>（换成自己的域名），重建平台容器后刷新页面。
      </template>
      <template v-else>请联系平台管理员配置 HTTPS 反向代理，再接入机器人。</template>
    </div>
    <RouterLink v-if="route.path === '/bots/new' && !route.query.resume && !auth.config.telegram_https_configured"
                class="btn" to="/">返回我的机器人</RouterLink>
    <slot v-else />
  </component>
</template>
<style scoped>
code { overflow-wrap: anywhere; }
</style>
