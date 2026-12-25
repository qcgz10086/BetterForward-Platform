<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Bot as BotIcon, Plus, ArrowUpRight, MessageSquare, Users, Send, Activity, RefreshCw } from 'lucide-vue-next'
import { useAuth } from '../stores/auth'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'
import StatusBadge from '../components/StatusBadge.vue'
import MessageTrend from '../components/MessageTrend.vue'
import type { Bot } from '../types'
const auth = useAuth(); const bots = ref<Bot[]>([]); const {busy, error, run} = useFeedback()
const totals = computed(() => bots.value.reduce((s, b) => ({incoming: s.incoming + (b.stats?.incoming_today || 0), outgoing: s.outgoing + (b.stats?.outgoing_today || 0), users: s.users + (b.stats?.users || 0)}), {incoming: 0, outgoing: 0, users: 0}))
const running = computed(() => bots.value.filter(b => b.status === 'running').length)
const trend = computed(() => {
  const days = new Map<string, {day: string; incoming: number; outgoing: number}>()
  for (const bot of bots.value) for (const row of bot.stats?.daily ?? []) {
    const value = days.get(row.day) ?? {day: row.day, incoming: 0, outgoing: 0}
    value.incoming += row.incoming
    value.outgoing += row.outgoing
    days.set(row.day, value)
  }
  return [...days.values()].sort((a, b) => a.day.localeCompare(b.day))
})
async function load() {await run(async () => {bots.value = await api('/api/bots')})}
onMounted(load)
</script>
<template>
  <div class="page-heading">
    <div><div class="eyebrow">OVERVIEW</div><h1>控制台总览</h1><p>{{ auth.user?.display_name }}，查看机器人运行状态和近期消息。</p></div>
    <RouterLink to="/bots/new" class="btn primary"><Plus :size="16" />接入机器人</RouterLink>
  </div>
  <div v-if="error" class="notice error mb" role="alert">{{ error }} <button class="btn link" @click="load">重试</button></div>
  <div class="metric-grid">
    <div class="metric"><BotIcon class="metric-icon" :size="18" /><span>运行中的机器人</span><strong>{{ running }}<small> / {{ bots.length }}</small></strong><small>{{ auth.user?.role === 'admin' ? '管理员配额不限' : '最多接入 ' + auth.user?.max_bots + ' 个机器人' }}</small></div>
    <div class="metric"><MessageSquare class="metric-icon" :size="18" /><span>今日收到消息</span><strong>{{ totals.incoming.toLocaleString() }}</strong><small>来自所有机器人</small></div>
    <div class="metric"><Send class="metric-icon" :size="18" /><span>今日回复消息</span><strong>{{ totals.outgoing.toLocaleString() }}</strong><small>面板与话题回复</small></div>
    <div class="metric"><Users class="metric-icon" :size="18" /><span>累计访客</span><strong>{{ totals.users.toLocaleString() }}</strong><small>各机器人访客合计</small></div>
  </div>

  <div class="dashboard-grid" :class="{'is-empty':!bots.length}">
    <section>
      <div class="dashboard-section-heading">
        <div class="row"><h2>我的托管机器人</h2><span class="badge">{{ bots.length }}</span></div>
        <button v-if="bots.length" class="icon-btn" aria-label="刷新列表" :disabled="busy" @click="load"><RefreshCw :size="16" /></button>
      </div>
      <div v-if="busy && !bots.length" class="panel loading">正在读取机器人…</div>
      <div v-else-if="!bots.length" class="panel empty dashboard-empty">
        <BotIcon :size="38" /><h2>接入你的第一个机器人</h2><p>用 Bot Token 接入，选择面板收件或话题群转发。</p>
        <RouterLink to="/bots/new" class="btn primary"><Plus :size="16" />开始接入</RouterLink>
      </div>
      <div v-else class="dashboard-bots">
        <article v-for="bot in bots" :key="bot.id" class="panel bot-card bot-card-compact">
          <div class="row between">
            <div class="bot-meta" style="margin:0">
              <span class="avatar"><BotIcon :size="21" /></span>
              <div><h3>{{ bot.tg_bot_name }}</h3><small>@{{ bot.tg_bot_username }}</small></div>
            </div>
            <StatusBadge :status="bot.status" />
          </div>
          <div class="bot-data">
            <div><strong>{{ bot.stats?.incoming_today || 0 }}</strong><span>今日收到</span></div>
            <div><strong>{{ bot.stats?.outgoing_today || 0 }}</strong><span>今日回复</span></div>
            <div><strong>{{ bot.stats?.users || 0 }}</strong><span>累计访客</span></div>
          </div>
          <div class="row between wrap">
            <span class="row gap-sm muted" style="font-size:10px"><Activity :size="13" />{{ bot.group_title || (bot.panel_only ? '仅面板收件' : '尚未绑定话题群') }}</span>
            <RouterLink :to="(bot.group_id || bot.panel_only) ? '/bots/' + bot.id + '?tab=inbox' : '/bots/new?resume=' + bot.id" class="btn link">
              {{ (bot.group_id || bot.panel_only) ? '打开工作台' : '继续绑定' }}<ArrowUpRight :size="15" />
            </RouterLink>
          </div>
          <p v-if="bot.status_message" class="error-text mt">{{ bot.status_message }}</p>
        </article>
      </div>
    </section>

    <section v-if="bots.length" class="dashboard-trend">
      <MessageTrend :daily="trend" />
      <p class="subtle-line">消息统计按每个机器人设置的时区汇总。</p>
    </section>
  </div>
</template>
