<script setup lang="ts">
import { Bot, Plus, User, Shield } from 'lucide-vue-next'
import { useAuth } from '../stores/auth'
const auth = useAuth()
const adminSections = [
  {path: '/admin/users', label: '用户管理'},
  {path: '/admin/invites', label: '邀请码'},
  {path: '/admin/system', label: '系统设置'},
]
</script>
<template>
  <div class="tma-shell">
    <header class="tma-header">
      <span class="brand-mark"><Bot :size="19" /></span>
      <strong>BetterForward</strong><span class="badge">beta</span>
    </header>
    <main class="page">
      <nav v-if="auth.user?.role === 'admin' && $route.meta.admin" class="tabs" aria-label="平台管理">
        <RouterLink v-for="section in adminSections" :key="section.path"
                    :to="section.path" active-class="active">{{ section.label }}</RouterLink>
      </nav>
      <slot />
    </main>
    <nav class="tabbar">
      <RouterLink to="/"><Bot :size="21" />我的 Bot</RouterLink>
      <RouterLink to="/bots/new"><Plus :size="21" />添加 Bot</RouterLink>
      <RouterLink v-if="auth.user?.role === 'admin'" to="/admin/users"
                  :class="{'router-link-active': $route.meta.admin}"><Shield :size="21" />管理后台</RouterLink>
      <RouterLink to="/profile"><User :size="21" />我的</RouterLink>
    </nav>
  </div>
</template>
