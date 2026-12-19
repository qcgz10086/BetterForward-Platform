<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowUpRight, Bot, LayoutDashboard, Plus, User, Users, Ticket, Settings, Menu, Sun, Moon, LogOut, X } from 'lucide-vue-next'
import { useAuth } from '../stores/auth'
import { dark, setTheme } from '../env/tma'
const auth = useAuth(); const router = useRouter(); const drawer = ref(false)
const links = [{path: '/', label: '我的机器人', icon: LayoutDashboard}, {path: '/bots/new', label: '接入机器人', icon: Plus}, {path: '/profile', label: '个人中心', icon: User}]
const adminLinks = [{path: '/admin/users', label: '用户管理', icon: Users}, {path: '/admin/invites', label: '邀请码', icon: Ticket}, {path: '/admin/system', label: '系统设置', icon: Settings}]
function logout() {auth.logout(); router.push('/login')}
</script>
<template>
  <div class="web-shell">
    <button v-if="drawer" class="drawer-overlay" aria-label="关闭导航" @click="drawer = false"></button>
    <aside class="sidebar" :class="{open: drawer}">
      <RouterLink to="/" class="brand"><span class="brand-mark"><ArrowUpRight :size="21" /></span><span>BetterForward<small>机器人托管控制台</small></span></RouterLink>
      <button class="icon-btn drawer-close" aria-label="关闭导航" @click="drawer = false"><X :size="18" /></button>
      <div class="nav-caption">工作空间</div>
      <nav><RouterLink v-for="link in links" :key="link.path" :to="link.path" :class="{active: $route.path === link.path}" @click="drawer = false"><component :is="link.icon" :size="18" />{{ link.label }}</RouterLink></nav>
      <template v-if="auth.user?.role === 'admin'"><div class="nav-caption">平台管理</div><nav><RouterLink v-for="link in adminLinks" :key="link.path" :to="link.path" :class="{active: $route.path === link.path}" @click="drawer = false"><component :is="link.icon" :size="18" />{{ link.label }}</RouterLink></nav></template>
      <div class="sidebar-footer"><Bot :size="18" /><span>让每条消息都有回应<small>BetterForward · {{ new Date().getFullYear() }}</small></span></div>
    </aside>
    <div class="workspace"><header class="topbar"><div class="row"><button class="icon-btn menu-button" aria-label="打开导航" @click="drawer = true"><Menu :size="20" /></button><span class="muted">工作空间 <span class="slash">/</span> 控制台</span></div><div class="row"><button class="icon-btn" aria-label="切换主题" @click="setTheme(!dark)"><Sun v-if="dark" :size="18" /><Moon v-else :size="18" /></button><RouterLink to="/profile" class="user-chip"><span class="avatar small">{{ auth.user?.display_name?.slice(0, 1).toUpperCase() }}</span>{{ auth.user?.display_name }}</RouterLink><button class="icon-btn" aria-label="退出登录" @click="logout"><LogOut :size="17" /></button></div></header><main class="page"><slot /></main></div>
  </div>
</template>
