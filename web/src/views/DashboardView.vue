<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Bot, RefreshCw, Inbox, MessageSquare, ShieldAlert, PlusCircle, Settings2 } from 'lucide-vue-next'
import { useWorkspace, workspaceUrl } from '../stores/workspace'
import StatusBadge from '../components/StatusBadge.vue'
import MessageTrend from '../components/MessageTrend.vue'
import type { Stats } from '../types'
const work = useWorkspace()
const router = useRouter()
const bots = computed(() => work.bots)
const firstPending = computed(() => bots.value.find((b) => b.stats?.pending))
const running = computed(() => bots.value.filter((b) => b.status === 'running').length)
const totals = computed(() =>
  bots.value.reduce(
    (sum, b) => ({
      incoming: sum.incoming + (b.stats?.incoming_today ?? 0),
      blocked: sum.blocked + (b.stats?.blocked_today ?? 0),
    }),
    { incoming: 0, blocked: 0 },
  ),
)
const scope = ref('all')
const trend = computed(() => {
  const days = new Map<string, Stats['daily'][number]>()
  for (const bot of bots.value) {
    if (scope.value !== 'all' && String(bot.id) !== scope.value) continue
    for (const row of bot.stats?.daily ?? []) {
      const value = days.get(row.day) ?? { day: row.day, incoming: 0, outgoing: 0, blocked: 0 }
      value.incoming += row.incoming
      value.outgoing += row.outgoing
      value.blocked += row.blocked ?? 0
      days.set(row.day, value)
    }
  }
  return [...days.values()].sort((a, b) => a.day.localeCompare(b.day)).slice(-7)
})
</script>
<template>
  <div class="max-w-7xl mx-auto space-y-6">
    <p v-if="work.error" class="notice error" role="alert">
      {{ work.error }} <button @click="work.reload">重试</button>
    </p>
    <div class="grid grid-cols-2 lg:grid-cols-4 gap-4 miniapp-stack">
      <div
        class="bg-white dark:bg-slate-900 rounded-2xl p-4 sm:p-5 border border-slate-200/80 dark:border-slate-800 shadow-2xs card-lift animate-fade stagger-1"
      >
        <div class="flex items-center justify-between">
          <span class="text-xs font-medium text-slate-500 dark:text-slate-400">托管机器人</span>
          <div
            class="w-8 h-8 rounded-lg bg-tg-50 dark:bg-tg-900/40 text-tg-600 dark:text-tg-400 flex items-center justify-center"
          >
            <Bot class="w-4 h-4" />
          </div>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span class="text-2xl font-bold text-slate-900 dark:text-white">{{ bots.length }}</span>
          <span class="text-xs text-emerald-600 dark:text-emerald-400 font-medium">{{
            bots.length && running === bots.length ? '全部在线' : running + ' 在线'
          }}</span>
        </div>
      </div>

      <div
        class="bg-white dark:bg-slate-900 rounded-2xl p-4 sm:p-5 border border-slate-200/80 dark:border-slate-800 shadow-2xs card-lift animate-fade stagger-2"
      >
        <div class="flex items-center justify-between">
          <span class="text-xs font-medium text-slate-500 dark:text-slate-400">待回复会话</span>
          <div
            class="w-8 h-8 rounded-lg bg-amber-50 dark:bg-amber-900/30 text-amber-600 dark:text-amber-400 flex items-center justify-center"
          >
            <Inbox class="w-4 h-4" />
          </div>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span class="text-2xl font-bold text-slate-900 dark:text-white">{{ work.pending }}</span>
          <button
            type="button"
            v-if="firstPending"
            @click="router.push(workspaceUrl(firstPending) + '?tab=inbox&pending=1')"
            class="text-xs text-tg-600 dark:text-tg-400 hover:underline font-medium"
          >
            去处理 →
          </button>
        </div>
      </div>

      <div
        class="bg-white dark:bg-slate-900 rounded-2xl p-4 sm:p-5 border border-slate-200/80 dark:border-slate-800 shadow-2xs card-lift animate-fade stagger-3"
      >
        <div class="flex items-center justify-between">
          <span class="text-xs font-medium text-slate-500 dark:text-slate-400">今日接收消息</span>
          <div
            class="w-8 h-8 rounded-lg bg-emerald-50 dark:bg-emerald-900/30 text-emerald-600 dark:text-emerald-400 flex items-center justify-center"
          >
            <MessageSquare class="w-4 h-4" />
          </div>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span class="text-2xl font-bold text-slate-900 dark:text-white">{{ totals.incoming }}</span>
          <span class="text-xs text-slate-400">双向转发</span>
        </div>
      </div>

      <div
        class="bg-white dark:bg-slate-900 rounded-2xl p-4 sm:p-5 border border-slate-200/80 dark:border-slate-800 shadow-2xs card-lift animate-fade stagger-4"
      >
        <div class="flex items-center justify-between">
          <span class="text-xs font-medium text-slate-500 dark:text-slate-400"
            ><span title="今日仍在拦截箱中的消息">今日拦截广告</span></span
          >
          <div
            class="w-8 h-8 rounded-lg bg-rose-50 dark:bg-rose-900/30 text-rose-600 dark:text-rose-400 flex items-center justify-center"
          >
            <ShieldAlert class="w-4 h-4" />
          </div>
        </div>
        <div class="mt-3 flex items-baseline gap-2">
          <span class="text-2xl font-bold text-slate-900 dark:text-white">{{ totals.blocked }}</span>
          <span class="text-xs text-slate-400">规则 + ML + AI</span>
        </div>
      </div>
    </div>

    <!-- Main Grid: Bots List + MessageTrend -->
    <div class="grid grid-cols-1 xl:grid-cols-12 gap-6 miniapp-stack">
      <!-- Bots Cards -->
      <div class="min-w-0 xl:col-span-5 space-y-4">
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2">
            <h2 class="text-sm font-bold text-slate-800 dark:text-slate-100">我的托管机器人</h2>
            <button class="muted" aria-label="刷新列表" :disabled="work.busy" @click="work.reload">
              <RefreshCw :size="13" :class="{ 'animate-spin-icon': work.busy }" />
            </button>
          </div>
          <button
            type="button"
            @click="router.push('/bots/new')"
            class="text-xs font-semibold text-tg-600 dark:text-tg-400 hover:underline flex items-center gap-1"
          >
            <PlusCircle class="w-3.5 h-3.5" /> 接入新机器人
          </button>
        </div>

        <div class="space-y-3">
          <div v-if="work.busy && !bots.length" class="panel loading">正在读取机器人…</div>
          <div v-else-if="!bots.length && !work.error" class="panel empty">
            <Bot :size="36" />
            <h2>接入你的第一个机器人</h2>
            <p>使用 Bot Token 接入，选择面板收件或话题群转发。</p>
            <RouterLink class="btn primary" to="/bots/new">开始接入</RouterLink>
          </div>
          <div
            v-for="bot in bots"
            :key="bot.id"
            class="bg-white dark:bg-slate-900 rounded-2xl p-4 border border-slate-200/80 dark:border-slate-800 hover:border-tg-400 dark:hover:border-tg-600 shadow-2xs card-lift animate-fade"
          >
            <div class="flex items-start justify-between gap-3">
              <div class="flex items-center gap-3 min-w-0">
                <div
                  class="w-10 h-10 rounded-xl bg-linear-to-br from-tg-500 to-sky-600 text-white font-bold text-sm flex items-center justify-center shrink-0"
                >
                  {{ Array.from(bot.tg_bot_name)[0] }}
                </div>
                <div class="min-w-0">
                  <div class="flex items-center gap-2 flex-wrap">
                    <span class="font-bold text-sm text-slate-900 dark:text-white truncate">{{
                      bot.tg_bot_name
                    }}</span>
                    <StatusBadge :status="bot.status" />
                  </div>
                  <div class="truncate text-xs font-mono text-slate-500 dark:text-slate-400 mt-0.5">
                    {{ '@' + bot.tg_bot_username }}
                  </div>
                </div>
              </div>
              <StatusBadge v-if="bot.stats?.presence" :status="bot.stats.presence" />
            </div>

            <div class="mt-3 flex flex-wrap items-center gap-2 text-[11px] wrap-anywhere">
              <span
                class="px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 font-medium"
              >
                {{ bot.panel_only ? '📥 面板收件箱（免建群）' : bot.group_title || '💬 话题群绑定' }}
              </span>
              <span
                v-if="bot.stats?.moderation || bot.stats?.translation"
                class="px-2 py-0.5 rounded-md bg-violet-50 dark:bg-violet-950/60 text-violet-700 dark:text-violet-300 font-medium"
              >
                ✨ AI {{ bot.stats?.moderation ? '防广告' : '' }}{{ bot.stats?.translation ? ' · 翻译' : '' }}
              </span>
              <span
                class="px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 font-mono"
              >
                {{ bot.language }}
              </span>
            </div>

            <div
              class="mt-4 pt-3 border-t border-slate-100 dark:border-slate-800 flex flex-wrap items-center justify-between gap-2"
            >
              <div class="flex items-center gap-4 text-xs text-slate-500 dark:text-slate-400">
                <span
                  >待回
                  <strong class="text-amber-600 dark:text-amber-400">{{ bot.stats?.pending ?? '—' }}</strong></span
                >
                <span
                  >今日
                  <strong class="text-slate-800 dark:text-slate-200">{{
                    bot.stats?.incoming_today ?? '—'
                  }}</strong></span
                >
                <span
                  >拦截
                  <strong class="text-rose-600 dark:text-rose-400">{{
                    bot.stats?.blocked_today ?? '—'
                  }}</strong></span
                >
              </div>
              <div class="flex items-center gap-1.5">
                <button
                  type="button"
                  @click="router.push(workspaceUrl(bot))"
                  class="px-3 py-1.5 rounded-lg text-xs font-semibold bg-tg-600 hover:bg-tg-700 text-white transition"
                >
                  {{ bot.panel_only || bot.group_id ? '进入收件箱' : '继续绑定' }}
                </button>
                <button
                  type="button"
                  v-if="bot.panel_only || bot.group_id"
                  @click="router.push(workspaceUrl(bot) + '?tab=desk')"
                  class="p-1.5 rounded-lg text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800 transition"
                  title="机器人设置"
                >
                  <Settings2 class="w-4 h-4" />
                </button>
              </div>
            </div>
            <p v-if="bot.status_message" class="error-text mt-2">{{ bot.status_message }}</p>
          </div>
        </div>
      </div>
      <MessageTrend class="xl:col-span-7 min-w-0" :daily="trend" :bots="bots" v-model:scope="scope" />
    </div>
  </div>
</template>
