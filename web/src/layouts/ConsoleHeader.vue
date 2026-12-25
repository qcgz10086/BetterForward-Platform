<script setup lang="ts">
import { computed, ref, defineAsyncComponent } from 'vue'
import { Menu, Moon, Sun, Plus, LogIn, X } from 'lucide-vue-next'
import { useRoute } from 'vue-router'
import { useWorkspace } from '../stores/workspace'
import { speed } from '../composables/motion'
import { dark, setTheme } from '../env/tma'
import ConsoleNav from './ConsoleNav.vue'
import ConsoleModal from '../components/ConsoleModal.vue'
const LoginView = defineAsyncComponent(() => import('../views/LoginView.vue'))
const loginPreview = ref(false)
defineProps<{ mobile?: boolean }>()
const drawer = ref(false)
const work = useWorkspace()
const route = useRoute()
const title = computed(() => {
  const b = work.active
  if (route.name === 'bot-detail')
    return [
      '机器人工作台',
      b ? b.tg_bot_name + ' (@' + b.tg_bot_username + ') · 全功能配置与收件箱' : '全功能配置与收件箱',
    ]
  if (route.meta.admin) return ['管理员控制台', '用户配额、邀请码管理、全局注册模式与单机版数据导入']
  if (route.path === '/preview') return ['访客端页面预览', '机器人公开主页与访客个人资料']
  if (route.path === '/profile') return ['个人中心', '网页密码安全与 Telegram 账号绑定管理']
  return ['控制台总览', '托管机器人运行态、消息趋势与快捷接入']
})
</script>
<template>
  <header
    class="h-16 px-4 sm:px-6 ios-glass-bar border-b border-slate-200/70 dark:border-slate-800/70 flex items-center justify-between gap-3 shrink-0 relative z-20"
  >
    <div class="flex items-center gap-3 min-w-0">
      <button
        class="icon-btn -ml-2"
        :class="{ 'lg:!hidden': !mobile }"
        aria-label="打开导航"
        :aria-expanded="drawer"
        @click="drawer = true"
      >
        <Menu :size="20" />
      </button>
      <div class="min-w-0">
        <h1 class="text-base sm:text-lg truncate">{{ title[0] }}</h1>
        <p v-if="!mobile" class="text-xs muted truncate hidden sm:block">{{ title[1] }}</p>
      </div>
    </div>
    <div class="flex items-center gap-2 shrink-0">
      <select
        v-if="!mobile"
        v-model.number="speed"
        class="hidden sm:inline-block text-xs font-medium rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-100/80 dark:bg-slate-800/80 text-slate-600 dark:text-slate-300 px-2 py-1.5"
        aria-label="动效速度"
      >
        <option :value="0.65">动效: 利落</option>
        <option :value="1">动效: 柔缓 iOS</option>
        <option :value="1.5">动效: 慢享</option>
      </select>
      <button
        v-if="!mobile"
        class="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-slate-600 dark:text-slate-300 bg-slate-100 dark:bg-slate-800 hover:bg-slate-200 dark:hover:bg-slate-700"
        @click="loginPreview = true"
      >
        <LogIn :size="14" /> 登录页预览
      </button>
      <button class="icon-btn" aria-label="切换主题" @click="setTheme(!dark)">
        <Sun v-if="dark" :size="16" /><Moon v-else :size="16" />
      </button>
      <RouterLink
        to="/bots/new"
        aria-label="接入机器人"
        class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold text-white bg-tg-600 hover:bg-tg-700 shadow-sm shadow-tg-600/20"
        ><Plus :size="14" /><span class="hidden sm:inline" v-if="!mobile">接入机器人</span></RouterLink
      >
    </div>
  </header>
  <ConsoleModal v-if="loginPreview" compact label="登录页预览" v-slot="{ dismiss }" @close="loginPreview = false">
    <button class="icon-btn absolute top-3 right-3 z-10" aria-label="关闭登录预览" @click="dismiss"><X :size="16" /></button>
    <LoginView preview />
  </ConsoleModal>
  <Teleport to="body">
    <Transition enter-active-class="animate-backdrop" leave-active-class="animate-backdrop-out">
      <button
        v-if="drawer"
        class="fixed inset-0 z-40 bg-slate-900/50"
        aria-label="关闭菜单"
        @click="drawer = false"
      />
    </Transition>
    <Transition enter-active-class="animate-mobile-drawer" leave-active-class="animate-mobile-drawer-out">
      <ConsoleNav
        v-if="drawer"
        mobile
        class="fixed inset-y-0 left-0 z-50 shadow-2xl"
        @close="drawer = false"
        @keydown.esc="drawer = false"
      />
    </Transition>
  </Teleport>
</template>
