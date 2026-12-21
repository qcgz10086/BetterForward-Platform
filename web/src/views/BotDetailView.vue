<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Activity, Ban, ChevronDown, Languages, Save, Send, ShieldCheck, SlidersHorizontal, Users } from 'lucide-vue-next'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'
import InboxPanel from '../components/InboxPanel.vue'
import InboxSettings from '../components/InboxSettings.vue'
import AiPanel from '../components/AiPanel.vue'
import ReplyPanel from '../components/ReplyPanel.vue'
import KeywordPanel from '../components/KeywordPanel.vue'
import MessageTrend from '../components/MessageTrend.vue'
import VisitorPanel from '../components/VisitorPanel.vue'
import BroadcastPanel from '../components/BroadcastPanel.vue'
import StatusBadge from '../components/StatusBadge.vue'
import BotMaintenance from '../components/BotMaintenance.vue'
import BotConnectionForm from '../components/BotConnectionForm.vue'
import CaptchaPanel from '../components/CaptchaPanel.vue'
import BackupPanel from '../components/BackupPanel.vue'
import type { Bot, BroadcastTask, CaptchaSettings, Stats } from '../types'

const route = useRoute(); const router = useRouter(); const {busy, error, run} = useFeedback()
const bot = ref<Bot>(); const stats = ref<Stats>(); const active = ref('stats')
type GeneralSettings = Record<string, string | null>
const general = reactive<GeneralSettings>({})
const initialGeneral = ref<GeneralSettings>()
const captcha = ref<CaptchaSettings>()
const permissions = reactive<any>({defaults: {}, permission_restricted_reply_enabled: 'enable', permission_restricted_reply_message: ''})
const broadcastTask = ref<BroadcastTask>()
const timeZones = computed(() => [...new Set(['Asia/Shanghai', 'Asia/Tokyo', 'UTC', 'Europe/London', 'America/New_York',
  general.time_zone || 'UTC', ...(Intl.supportedValuesOf?.('timeZone') || [])])])
const tabs = [{key: 'inbox', label: '收件箱', icon: Send}, {key:'desk',label:'接待与主页',icon: SlidersHorizontal}, {key: 'stats', label: '数据概览', icon: Activity}, {key: 'general', label: '基础与欢迎语', icon: SlidersHorizontal}, {key: 'captcha', label: '人机验证', icon: ShieldCheck}, {key: 'auto', label: '自动回复', icon: ChevronDown}, {key: 'templates', label: '快捷模板', icon: Send}, {key: 'permissions', label: '内容权限与反垃圾', icon: Ban}, {key: 'ai', label: 'AI 防广告与翻译', icon: Languages}, {key: 'visitors', label: '访客与广播', icon: Users}]
const base = computed(() => '/api/bots/' + route.params.id)
async function loadBot() {const result = await api<Bot>(base.value); bot.value = result; stats.value = result.stats}
async function loadTab() {
  if (!bot.value) await loadBot()
  if (active.value === 'stats') stats.value = await api(base.value + '/stats')
  if (active.value === 'general') {
    initialGeneral.value = await api<GeneralSettings>(base.value + '/general')
    Object.assign(general, initialGeneral.value)
  }
  if (active.value === 'captcha') captcha.value = await api<CaptchaSettings>(base.value + '/captcha')
  if (active.value === 'permissions') Object.assign(permissions, await api(base.value + '/permissions'))
}
async function save(path: string, value: unknown, message = '已保存') {await run(async () => {await api(base.value + path, 'PUT', value); await loadTab()}, message)}
function saveGeneral() {
  const original = initialGeneral.value
  if (!original) return
  const keys = Object.keys(original).filter(key => general[key] !== original[key])
  const changes = Object.fromEntries(keys.map(key => [key, general[key]]))
  if (keys.some(key => key.startsWith('tguard_'))) keys.push('tguard_api_url', 'tguard_api_key')
  const expected = Object.fromEntries(keys.map(key => [key, original[key]]))
  return save('/general', {...changes, expected})
}
async function connectionUpdated(result: Bot) {
  bot.value = result
  await run(async () => {
    if (active.value === 'stats') await loadTab()
  })
}
async function toggle(enable: boolean) {
  if (!bot.value) return
  await run(async () => {
    const result = await api<Bot>(base.value + '/toggle', 'POST', {enabled: enable})
    bot.value = result
    if (result.status === 'error') throw new Error(result.status_message || '启动失败')
    if (active.value === 'stats') await loadTab()
  }, '状态已更新')
}
function chooseTab(key: string) {
  if (key !== active.value) void router.replace({query: {...route.query, tab: key}})
}
watch(() => route.query.tab, async key => {
  if (route.name !== 'bot-detail') return
  active.value = tabs.find(tab => tab.key === key)?.key || 'stats'
  captcha.value = undefined
  initialGeneral.value = undefined
  await run(loadTab)
}, {immediate: true})
</script>
<template>
  <div v-if="bot" class="stack"><div class="page-heading"><div><div class="eyebrow">BOT WORKSPACE</div><div class="row wrap"><h1>{{ bot.tg_bot_name }}</h1><StatusBadge :status="bot.status" /></div><p>@{{ bot.tg_bot_username }} <span class="slash">/</span> {{ bot.group_title || (bot.panel_only ? '仅面板收件' : '等待绑定话题群') }}</p></div><div class="row"><button v-if="bot.status === 'error' && bot.is_enabled" class="btn" :disabled="busy" @click="toggle(true)">重试启动</button><button class="btn" :disabled="busy" @click="toggle(!bot.is_enabled)">{{ bot.is_enabled ? '暂停机器人' : '启动机器人' }}</button><button class="btn" @click="router.back()">返回</button></div></div><div v-if="error || bot.status_message" class="notice error" role="alert">{{ error || bot.status_message }}
      <button v-if="error && (initialGeneral || captcha)" class="btn small" :disabled="busy" @click="run(loadTab)">重新读取设置</button>
    </div><div class="tabs"><button v-for="tab in tabs" :key="tab.key" :disabled="busy" :class="{active: active === tab.key}" @click="chooseTab(tab.key)"><component :is="tab.icon" :size="14" /> {{ tab.label }}</button></div>
    <BotConnectionForm v-if="active === 'general' || bot.status === 'error'" :bot="bot"
                       :disabled="busy" @updated="connectionUpdated" />
    <InboxPanel v-if="active === 'inbox'" :bot="bot" :key="bot.group_id ?? 0" />
    <InboxSettings v-else-if="active === 'desk'" :bot="bot" />
    <template v-else-if="active === 'stats'"><div class="metric-grid"><div class="metric"><span>今日收到</span><strong>{{ stats?.incoming_today || 0 }}</strong><small>访客消息</small></div><div class="metric"><span>今日回复</span><strong>{{ stats?.outgoing_today || 0 }}</strong><small>管理员消息</small></div><div class="metric"><span>累计访客</span><strong>{{ stats?.users || 0 }}</strong><small>所有对话</small></div><div class="metric"><span>今日活跃</span><strong>{{ stats?.active_users_today || 0 }}</strong><small>活跃访客</small></div></div><MessageTrend :daily="stats?.daily ?? []" /></template>
    <template v-else-if="active === 'general'">
      <form v-if="initialGeneral" class="panel" @submit.prevent="saveGeneral"><div class="panel-heading"><div><h2>基础与欢迎语</h2><p>设置访客发送 /start 或 /help 时收到的回复，以及机器人时区。</p></div><button class="btn primary" :disabled="busy"><Save :size="15" />保存设置</button></div><div class="form-grid"><label class="field full">默认欢迎语<textarea v-model="general.default_message" placeholder="留空恢复默认欢迎语"></textarea></label><label class="field">时区<select v-model="general.time_zone"><option v-for="zone in timeZones" :key="zone">{{ zone }}</option></select></label><label class="field">封禁访客自动回复<select v-model="general.blocked_user_reply_enabled"><option value="enable">启用</option><option value="disable">停用</option></select></label><label class="field full">封禁回复文案<textarea v-model="general.blocked_user_reply_message"></textarea></label><label class="field">TGuard API 地址<input v-model="general.tguard_api_url" type="url" /></label><label class="field">TGuard API 密钥<input v-model="general.tguard_api_key" type="password" /></label></div></form>
      <div v-else-if="busy" class="loading">正在读取基础设置…</div>
      <button v-else class="btn" @click="run(loadTab)">重新读取基础设置</button>
    </template>
    <template v-else-if="active === 'captcha'">
      <CaptchaPanel v-if="captcha" :bot-id="bot.id" :settings="captcha" :disabled="busy" @reload="run(loadTab)" @save="save('/captcha', $event)" />
      <div v-else-if="busy" class="loading">正在读取验证设置…</div>
      <button v-else class="btn" @click="run(loadTab)">重新读取验证设置</button>
    </template>
    <div v-else-if="active === 'permissions'" class="stack">
      <form class="panel" @submit.prevent="save('/permissions', permissions)">
        <div class="panel-heading">
          <div><h2>媒体权限</h2><p>设置访客默认可以发送的内容类型。</p></div>
          <button class="btn primary" :disabled="busy"><Save :size="15" />保存设置</button>
        </div>
        <div class="form-grid">
          <label v-for="key in ['photo', 'sticker', 'video', 'voice', 'file', 'link', 'username']" :key="key" class="field">
            {{ key }}
            <select v-model="permissions.defaults[key]"><option value="enable">允许</option><option value="disable">禁止</option></select>
          </label>
          <label class="field">权限拦截时回复
            <select v-model="permissions.permission_restricted_reply_enabled"><option value="enable">启用</option><option value="disable">停用</option></select>
          </label>
          <label class="field full">权限拦截回复<textarea v-model="permissions.permission_restricted_reply_message"></textarea></label>
        </div>
      </form>
      <KeywordPanel :bot-id="bot.id" />
    </div>
    <AiPanel v-else-if="active === 'ai'" :key="bot.id" :bot-id="bot.id" />
    <ReplyPanel v-else-if="active === 'auto' || active === 'templates'"
                :bot-id="bot.id" :key="active" :automatic="active === 'auto'" />
    <template v-else-if="active === 'visitors'">
      <VisitorPanel :bot="bot" :key="bot.group_id ?? 0" />
      <BroadcastPanel :bot="bot" :disabled="busy" v-model:task="broadcastTask" @failed="run(loadBot)" />
    </template>
    <BackupPanel v-if="active === 'general'" :bot="bot" />
    <BotMaintenance v-if="active === 'general'" :bot="bot" :disabled="busy" />
  </div><div v-else-if="error" class="notice error" role="alert">{{ error }}</div><div v-else class="loading">正在加载机器人…</div>
</template>
