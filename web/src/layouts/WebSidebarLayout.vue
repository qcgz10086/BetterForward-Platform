<script setup lang="ts">
import {computed, onMounted, ref, watch} from 'vue'
import {useRoute, useRouter} from 'vue-router'
import {Bot, ChevronRight, CircleUserRound, LayoutDashboard, LogOut, Menu, Moon, Plus, Send, Settings, Sun, Ticket, Users, X} from 'lucide-vue-next'
import {api} from '../api/client'
import {useAuth} from '../stores/auth'
import {dark, setTheme} from '../env/tma'
import type {Bot as HostedBot} from '../types'

const auth=useAuth()
const router=useRouter()
const route=useRoute()
const drawer=ref(false)
const bots=ref<HostedBot[]>([])
const workspaceLinks=[{path:'/',label:'控制台总览',icon:LayoutDashboard}]
const adminLinks=[
  {path:'/admin/users',label:'用户管理',icon:Users},
  {path:'/admin/invites',label:'邀请码',icon:Ticket},
  {path:'/admin/system',label:'系统设置',icon:Settings},
]
const pageName=computed(()=>{
  if(route.path==='/')return '控制台总览'
  if(route.path==='/bots/new')return '接入机器人'
  if(route.path.startsWith('/bots/'))return '机器人工作台'
  if(route.path==='/profile')return '个人中心'
  return adminLinks.find(item=>item.path===route.path)?.label||'工作空间'
})
async function loadBots(){
  try{bots.value=await api<HostedBot[]>('/api/bots')}
  catch{bots.value=[]}
}
function target(bot:HostedBot){
  return bot.status==='pending_group'?'/bots/new?resume='+bot.id:'/bots/'+bot.id+'?tab=inbox'
}
function botActive(bot:HostedBot){
  return route.path==='/bots/'+bot.id || (route.path==='/bots/new'&&String(route.query.resume||'')===String(bot.id))
}
function logout(){auth.logout();router.push('/login')}
onMounted(()=>void loadBots())
watch(()=>route.path,()=>void loadBots())
</script>

<template>
  <div class="web-shell">
    <button v-if="drawer" class="drawer-overlay" aria-label="关闭导航" @click="drawer=false"></button>
    <aside class="sidebar" :class="{open:drawer}">
      <RouterLink to="/" class="brand" @click="drawer=false">
        <span class="brand-mark"><Send :size="19" /></span>
        <span class="brand-title">BetterForward
          <small>机器人托管控制台</small>
          <span class="brand-badges"><i>PLATFORM</i><b>beta</b></span>
        </span>
      </RouterLink>
      <button class="icon-btn drawer-close" aria-label="关闭导航" @click="drawer=false"><X :size="18" /></button>

      <div class="nav-caption">核心工作区</div>
      <nav>
        <RouterLink v-for="item in workspaceLinks" :key="item.path" :to="item.path"
                    :class="{active:route.path===item.path}" @click="drawer=false">
          <component :is="item.icon" :size="17" />{{ item.label }}
        </RouterLink>
      </nav>

      <div class="nav-caption nav-caption-row"><span>我的机器人</span><span class="nav-count">{{ bots.length }}</span></div>
      <nav class="bot-nav">
        <RouterLink v-for="bot in bots" :key="bot.id" :to="target(bot)" :title="bot.tg_bot_name"
                    :class="{active:botActive(bot)}" @click="drawer=false">
          <span class="bot-nav-icon"><Bot :size="16" /><i :class="bot.status==='running'?'healthy':bot.status==='error'?'failed':'waiting'"></i></span>
          <span class="bot-nav-name">{{ bot.tg_bot_name }}</span>
          <ChevronRight :size="14" class="bot-nav-arrow" />
        </RouterLink>
        <p v-if="!bots.length" class="sidebar-empty">接入后，机器人会显示在这里。</p>
      </nav>
      <nav class="sidebar-add-nav">
        <RouterLink to="/bots/new" :class="{active:route.path==='/bots/new'&&!route.query.resume}" @click="drawer=false">
          <Plus :size="16" />接入机器人
        </RouterLink>
      </nav>

      <template v-if="auth.user?.role==='admin'">
        <div class="nav-caption">平台治理</div>
        <nav>
          <RouterLink v-for="item in adminLinks" :key="item.path" :to="item.path"
                      :class="{active:route.path===item.path}" @click="drawer=false">
            <component :is="item.icon" :size="17" />{{ item.label }}
          </RouterLink>
        </nav>
      </template>

      <div class="sidebar-status">
        <div class="sidebar-status-head">
          <span class="sidebar-status-title">Telegram 连接</span>
          <span class="sidebar-status-value" :class="{ready:auth.config.telegram_https_configured}">
            {{ auth.config.telegram_https_configured?'HTTPS 已配置':'需要配置' }}
          </span>
        </div>
        <small>Webhook · Mini App</small>
      </div>

      <RouterLink to="/profile" class="sidebar-account" @click="drawer=false">
        <span class="avatar small">{{ auth.user?.display_name?.slice(0,1).toUpperCase() }}</span>
        <span class="sidebar-account-copy"><strong>{{ auth.user?.display_name }}</strong><small>{{ auth.user?.role==='admin'?'超级管理员':'个人工作空间' }}</small></span>
        <CircleUserRound :size="16" class="account-chevron" />
      </RouterLink>
    </aside>

    <div class="workspace">
      <header class="topbar">
        <div class="row topbar-path">
          <button class="icon-btn menu-button" aria-label="打开导航" @click="drawer=true"><Menu :size="19" /></button>
          <span class="muted">工作空间</span><ChevronRight :size="13" class="topbar-separator" /><strong>{{ pageName }}</strong>
        </div>
        <div class="topbar-actions">
          <span class="badge beta-top">beta</span>
          <button class="icon-btn" aria-label="切换主题" @click="setTheme(!dark)"><Sun v-if="dark" :size="17" /><Moon v-else :size="17" /></button>
          <RouterLink to="/profile" class="user-chip"><span class="avatar small">{{ auth.user?.display_name?.slice(0,1).toUpperCase() }}</span><span class="topbar-user-name">{{ auth.user?.display_name }}</span></RouterLink>
          <button class="icon-btn" aria-label="退出登录" @click="logout"><LogOut :size="16" /></button>
        </div>
      </header>
      <main class="page"><slot /></main>
    </div>
  </div>
</template>

<style scoped>
.brand-title {min-width:0;font-weight:700;line-height:1.2}
.brand-badges {display:flex;align-items:center;gap:5px;margin-top:6px}
.brand-badges i,.brand-badges b {padding:2px 5px;border-radius:5px;font-style:normal;font-size:8px;line-height:1.3}
.brand-badges i {background:var(--accent-soft);color:#0369a1;letter-spacing:.06em}
.brand-badges b {background:#fef3c7;color:#a16207;font-weight:650}
:root.dark .brand-badges i {color:#7dd3fc}
:root.dark .brand-badges b {background:#422006;color:#fcd34d}
.nav-caption-row {display:flex;justify-content:space-between;align-items:center}
.nav-count {font:10px ui-monospace,SFMono-Regular,Consolas,monospace;color:var(--muted)}
.bot-nav {max-height:min(34vh,300px);overflow:auto;scrollbar-width:thin}
.sidebar .bot-nav a {min-width:0}
.bot-nav-icon {position:relative;display:inline-flex;flex:0 0 auto;color:var(--muted)}
.bot-nav-icon i {position:absolute;right:-2px;bottom:-1px;width:6px;height:6px;border:1px solid var(--panel);border-radius:50%;background:#f59e0b}
.bot-nav-icon i.healthy {background:#10b981}
.bot-nav-icon i.failed {background:#f43f5e}
.bot-nav-name {flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bot-nav-arrow {flex:0 0 auto;opacity:0;color:var(--muted);transition:opacity .15s ease}
.bot-nav a:hover .bot-nav-arrow,.bot-nav a.active .bot-nav-arrow {opacity:.8}
.sidebar-empty {padding:8px 10px;color:var(--muted);font-size:10px;line-height:1.6}
.sidebar-add-nav {margin-top:4px}
.sidebar-add-nav a {color:#0284c7!important}
:root.dark .sidebar-add-nav a {color:#7dd3fc!important}
.topbar-path {min-width:0}
.topbar-path strong {font-size:11px;font-weight:600;color:var(--text);white-space:nowrap}
.topbar-separator {flex:0 0 auto;color:#94a3b8}
.topbar-actions {flex:0 0 auto}
.beta-top {background:#fef3c7;color:#a16207}
.topbar .user-chip {margin-left:3px}
.sidebar-account {text-decoration:none}
@media(max-width:520px){
  .topbar-path {gap:5px}
  .topbar-path .muted {display:none}
  .topbar-path .topbar-separator {display:none}
  .topbar .topbar-user-name {display:none}
  .topbar-actions {gap:2px}
}
</style>
