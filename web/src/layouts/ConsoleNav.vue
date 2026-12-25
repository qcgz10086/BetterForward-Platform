<script setup lang="ts">
import { version as appVersion } from '../../package.json'
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Bot, ChevronRight, Globe, LayoutDashboard, LogOut, Send, ShieldCheck, UserCog, X } from 'lucide-vue-next'
import { useAuth } from '../stores/auth'
import { useWorkspace, workspaceUrl } from '../stores/workspace'
import { speed } from '../composables/motion'
defineProps<{ mobile?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const auth = useAuth()
const work = useWorkspace()
const route = useRoute()
const router = useRouter()
const items = computed(() => [
  { label: '控制台总览', icon: LayoutDashboard, to: '/', active: route.path === '/' },
  {
    label: '机器人工作台',
    icon: Bot,
    to: workspaceUrl(work.active),
    active: route.path.startsWith('/bots/'),
    badge: work.pending,
  },
  { label: '访客公开主页', icon: Globe, to: '/preview', active: route.path === '/preview' },
  ...(auth.user?.role === 'admin'
    ? [{ label: '系统管理', icon: ShieldCheck, to: '/admin/users', active: !!route.meta.admin }]
    : []),
  { label: '个人中心', icon: UserCog, to: '/profile', active: route.path === '/profile' },
])
function logout() {
  auth.logout()
  router.replace('/login')
}
</script>
<template>
  <aside
    class="flex flex-col w-64 max-w-full shrink-0 bg-white dark:bg-slate-900 border-r border-slate-200/80 dark:border-slate-800"
  >
    <div
      class="px-5 flex items-center gap-3 border-b border-slate-200/80 dark:border-slate-800 shrink-0"
      :class="mobile ? 'h-14' : 'h-16'"
    >
      <span
        class="size-9 rounded-xl bg-linear-to-br from-tg-500 to-tg-600 text-white grid place-items-center shadow-sm shadow-tg-500/30"
        ><Send :size="16"
      /></span>
      <div class="font-bold text-sm tracking-tight">
        BetterForward
        <div v-if="!mobile" class="flex gap-1.5 mt-0.5 text-[10px]">
          <span
            class="font-semibold tracking-wider px-1.5 py-0.5 rounded bg-tg-50 text-tg-600 dark:bg-tg-900/50 dark:text-tg-300"
            >PLATFORM</span
          >
          <span
            class="font-mono font-normal px-1.5 py-0.5 rounded bg-amber-100 text-amber-700 dark:bg-amber-900/40 dark:text-amber-300"
            >v{{ appVersion }}</span
          >
        </div>
      </div>
      <button v-if="mobile" class="icon-btn ml-auto" aria-label="关闭导航" @click="emit('close')">
        <X :size="18" />
      </button>
    </div>
    <nav class="flex-1 min-h-0 px-3 py-4 space-y-1 overflow-auto custom-scroll">
      <template v-for="(item, i) in items" :key="item.label">
        <div
          v-if="i === 0 || i === 3"
          class="px-3 pt-3 pb-1 text-[11px] font-semibold tracking-wider text-slate-400"
        >
          {{ i ? '平台治理' : '核心工作区' }}
        </div>
        <RouterLink
          :to="item.to"
          @click="emit('close')"
          class="flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-sm font-medium"
          :class="
            item.active
              ? 'bg-tg-50 text-tg-700 dark:bg-tg-900/40 dark:text-tg-300 shadow-2xs'
              : 'text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800'
          "
        >
          <component
            :is="item.icon"
            :size="16"
            :class="item.active ? 'text-tg-600 dark:text-tg-400' : 'text-slate-400'"
          />
          {{ item.label }}
          <span
            v-if="item.badge"
            class="ml-auto text-[10px] px-1.5 py-0.5 rounded-full font-semibold"
            :class="
              item.active
                ? 'bg-tg-600 text-white'
                : 'bg-slate-200 text-slate-700 dark:bg-slate-700 dark:text-slate-200'
            "
            >{{ item.badge }} 待回</span
          >
        </RouterLink>
      </template>
      <select v-if="mobile" v-model.number="speed" class="bot-picker w-full mt-4" aria-label="动效速度">
        <option :value="0.65">动效: 利落</option>
        <option :value="1">动效: 柔缓 iOS</option>
        <option :value="1.5">动效: 慢享</option>
      </select>
    </nav>
    <footer class="p-3 border-t border-slate-200/80 dark:border-slate-800 space-y-2">
      <div
        class="px-3 py-2 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200/60 dark:border-slate-700/60 text-xs text-slate-500 dark:text-slate-400"
      >
        <div class="flex justify-between">
          Telegram HTTPS
          <span
            v-if="auth.config.telegram_https_configured"
            class="flex items-center gap-1 text-emerald-600 dark:text-emerald-400"
            ><i class="size-1.5 rounded-full bg-emerald-500 status-dot-live" />已配置</span
          >
          <span v-else>待配置</span>
        </div>
        <div class="text-[11px] text-slate-400 mt-1 font-mono">Webhook · {{ work.bots.length }} Bots</div>
      </div>
      <div class="flex items-center">
        <RouterLink
          to="/profile"
          class="flex-1 min-w-0 flex items-center gap-2.5 px-3 py-2 rounded-xl hover:bg-slate-100 dark:hover:bg-slate-800"
          @click="emit('close')"
        >
          <span
            class="size-8 shrink-0 rounded-full bg-tg-600 text-white text-xs font-bold grid place-items-center"
            >{{ auth.user?.display_name.slice(0, 2).toUpperCase() }}</span
          >
          <div class="flex-1 min-w-0 text-xs font-semibold truncate">
            {{ auth.user?.display_name }}
            <div class="text-[11px] mt-0.5 font-normal muted truncate">
              {{ auth.user?.role === 'admin' ? '超级管理员' : '普通用户' }} ·
              {{ auth.user?.tg_user_id ? '已绑 TG' : '未绑 TG' }}
            </div>
          </div>
          <ChevronRight :size="14" class="text-slate-400" />
        </RouterLink>
        <button class="icon-btn" aria-label="退出登录" @click="logout"><LogOut :size="15" /></button>
      </div>
    </footer>
  </aside>
</template>
