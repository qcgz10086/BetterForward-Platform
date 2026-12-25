<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Activity,
  ArrowUpRight,
  Ban,
  BarChart3,
  HardDrive,
  Inbox,
  Languages,
  Save,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Store,
  Users,
} from 'lucide-vue-next'
import { useWorkspace, workspaceUrl } from '../stores/workspace'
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

const work = useWorkspace()
const route = useRoute()
function switchBot(event: Event) {
  const next = work.bots.find((b) => b.id === Number((event.target as HTMLSelectElement).value))
  if (next)
    router.push(
      next.group_id || next.panel_only ? { path: workspaceUrl(next), query: route.query } : workspaceUrl(next),
    )
}
const router = useRouter()
const { busy, error, run } = useFeedback()
const bot = ref<Bot>()
const stats = ref<Stats>()
const active = ref('inbox')
const section = ref('')
type GeneralSettings = Record<string, string | null>
const general = reactive<GeneralSettings>({})
const initialGeneral = ref<GeneralSettings>()
const captcha = ref<CaptchaSettings>()
const permissions = reactive<any>({
  defaults: {},
  permission_restricted_reply_enabled: 'enable',
  permission_restricted_reply_message: '',
})
const broadcastTask = ref<BroadcastTask>()
const timeZones = computed(() => [
  ...new Set([
    'Asia/Shanghai',
    'Asia/Tokyo',
    'UTC',
    'Europe/London',
    'America/New_York',
    general.time_zone || 'UTC',
    ...(Intl.supportedValuesOf?.('timeZone') || []),
  ]),
])
const tabs = [
  { key: 'inbox', label: '收件箱', icon: Inbox },
  { key: 'desk', label: '接待与主页', icon: Store },
  { key: 'captcha', label: '人机验证', icon: ShieldCheck },
  { key: 'ai', label: 'AI 防广告与翻译', icon: Sparkles },
  { key: 'rules', label: '规则 · 访客 · 广播', icon: SlidersHorizontal },
  { key: 'system', label: '连接 · 备份 · 维护', icon: HardDrive },
]
const ruleSections = [
  { key: 'permissions', label: '媒体权限与垃圾词', icon: Ban },
  { key: 'auto', label: '自动回复', icon: Activity },
  { key: 'templates', label: '快捷模板', icon: Send },
  { key: 'visitors', label: '访客与广播', icon: Users },
]
const systemSections = [
  { key: 'stats', label: '数据概览', icon: BarChart3 },
  { key: 'general', label: '连接、备份与维护', icon: HardDrive },
]
const legacySections: Record<string, { tab: string; section: string }> = {
  stats: { tab: 'system', section: 'stats' },
  general: { tab: 'system', section: 'general' },
  permissions: { tab: 'rules', section: 'permissions' },
  auto: { tab: 'rules', section: 'auto' },
  templates: { tab: 'rules', section: 'templates' },
  visitors: { tab: 'rules', section: 'visitors' },
}

const base = computed(() => '/api/bots/' + route.params.id)

async function loadBot(id = String(route.params.id)) {
  const result = await api<Bot>('/api/bots/' + id)
  if (String(route.params.id) !== id) return
  bot.value = result
  stats.value = result.stats
}
async function loadTab() {
  const id = String(route.params.id)
  if (!bot.value || String(bot.value.id) !== id) await loadBot(id)
  if (!bot.value || String(route.params.id) !== id) return
  if (active.value === 'system' && section.value === 'stats') {
    const result = await api<Stats>(base.value + '/stats')
    if (String(route.params.id) === id) stats.value = result
  }
  if (active.value === 'system' && section.value === 'general') {
    const result = await api<GeneralSettings>(base.value + '/general')
    if (String(route.params.id) !== id) return
    initialGeneral.value = result
    Object.assign(general, initialGeneral.value)
  }
  if (active.value === 'captcha') {
    const result = await api<CaptchaSettings>(base.value + '/captcha')
    if (String(route.params.id) === id) captcha.value = result
  }
  if (active.value === 'rules' && section.value === 'permissions') {
    const result = await api(base.value + '/permissions')
    if (String(route.params.id) === id) Object.assign(permissions, result)
  }
}
async function save(path: string, value: unknown, message = '已保存') {
  await run(async () => {
    await api(base.value + path, 'PUT', value)
    await loadTab()
  }, message)
}
function saveGeneral() {
  const original = initialGeneral.value
  if (!original) return
  const keys = Object.keys(original).filter((key) => general[key] !== original[key])
  const changes = Object.fromEntries(keys.map((key) => [key, general[key]]))
  if (keys.some((key) => key.startsWith('tguard_'))) keys.push('tguard_api_url', 'tguard_api_key')
  const expected = Object.fromEntries(keys.map((key) => [key, original[key]]))
  return save('/general', { ...changes, expected })
}
async function connectionUpdated(result: Bot) {
  bot.value = result
  void work.reload()
  if (active.value === 'system' && section.value === 'stats') await run(loadTab)
}
async function toggle(enable: boolean) {
  if (!bot.value) return
  await run(async () => {
    const result = await api<Bot>(base.value + '/toggle', 'POST', { enabled: enable })
    bot.value = result
    void work.reload()
    if (result.status === 'error') throw new Error(result.status_message || '启动失败')
    if (active.value === 'system' && section.value === 'stats') await loadTab()
  }, '状态已更新')
}
function chooseTab(key: string) {
  if (key === active.value) return
  const query = { ...route.query, tab: key, section: undefined as string | undefined }
  if (key === 'rules') query.section = 'permissions'
  else if (key === 'system') query.section = 'general'
  void router.replace({ query })
}
function chooseSection(key: string) {
  if (key !== section.value) void router.replace({ query: { ...route.query, section: key } })
}
let routeLoad = 0
async function waitForIdle() {
  while (busy.value)
    await new Promise<void>((resolve) => {
      const stop = watch(busy, (value) => {
        if (!value) {
          stop()
          resolve()
        }
      })
    })
}
watch(
  () => [route.params.id, route.query.tab, route.query.section],
  async ([requestedId, requested, requestedSection]) => {
    if (route.name !== 'bot-detail') return
    const current = ++routeLoad
    if (bot.value && String(bot.value.id) !== String(requestedId)) {
      bot.value = undefined
      stats.value = undefined
    }
    const requestedTab = typeof requested === 'string' ? requested : 'inbox'
    const legacy = legacySections[requestedTab]
    const nextTab = legacy?.tab || (tabs.some((tab) => tab.key === requestedTab) ? requestedTab : 'inbox')
    let nextSection = legacy?.section || (typeof requestedSection === 'string' ? requestedSection : '')
    if (nextTab === 'rules' && !ruleSections.some((item) => item.key === nextSection)) nextSection = 'permissions'
    if (nextTab === 'system' && !systemSections.some((item) => item.key === nextSection)) nextSection = 'general'
    if (nextTab !== 'rules' && nextTab !== 'system') nextSection = ''
    active.value = nextTab
    section.value = nextSection
    captcha.value = undefined
    initialGeneral.value = undefined
    await waitForIdle()
    if (current !== routeLoad) return
    await run(loadTab)
  },
  { immediate: true },
)
</script>

<template>
  <div v-if="bot" class="stack">
    <section
      class="bg-white dark:bg-slate-900 rounded-2xl border border-slate-200/80 dark:border-slate-800 p-3 sm:p-4 shadow-2xs space-y-3"
    >
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-2.5 flex-wrap min-w-0">
          <select
            class="bot-picker max-w-full !font-bold !py-1.5 !text-sm"
            aria-label="切换机器人"
            :value="bot.id"
            @change="switchBot"
          >
            <option v-for="b in work.bots.length ? work.bots : [bot]" :key="b.id" :value="b.id">
              {{ b.tg_bot_name }} (@{{ b.tg_bot_username }})
            </option>
          </select>
          <StatusBadge :status="bot.status" />
          <StatusBadge v-if="work.active?.stats" :status="work.active.stats.presence" />
          <span class="text-xs px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 muted">{{
            bot.panel_only ? '面板收件模式' : '话题群 ' + (bot.group_title || bot.group_id)
          }}</span>
        </div>
        <div class="row wrap gap-sm">
          <button
            v-if="bot.status === 'error' && bot.is_enabled"
            class="btn small"
            :disabled="busy"
            @click="toggle(true)"
          >
            重试启动
          </button>
          <button class="btn small" :disabled="busy" @click="toggle(!bot.is_enabled)">
            {{ bot.is_enabled ? '暂停机器人' : '启动机器人' }}
          </button>
          <RouterLink
            to="/preview"
            class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-tg-700 dark:text-tg-300 bg-tg-50 dark:bg-tg-900/40 hover:bg-tg-100 dark:hover:bg-tg-900/70"
            ><ArrowUpRight :size="14" />预览公开主页</RouterLink
          >
        </div>
      </div>
      <div class="tabs workspace-tabs" role="tablist" aria-label="机器人工作台">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          role="tab"
          :aria-selected="active === tab.key"
          :disabled="busy"
          :class="{ active: active === tab.key }"
          @click="chooseTab(tab.key)"
        >
          <component :is="tab.icon" :size="14" />{{ tab.label }}
        </button>
      </div>
    </section>
    <div v-if="error || bot.status_message" class="notice error" role="alert">
      {{ error || bot.status_message }}
      <button v-if="error && (initialGeneral || captcha)" class="btn small" :disabled="busy" @click="run(loadTab)">
        重新读取设置
      </button>
    </div>

    <nav
      v-if="active === 'rules' || active === 'system'"
      class="subtabs"
      :aria-label="active === 'rules' ? '规则与访客设置' : '系统设置'"
    >
      <button
        v-for="item in active === 'rules' ? ruleSections : systemSections"
        :key="item.key"
        :class="{ active: section === item.key }"
        :aria-pressed="section === item.key"
        @click="chooseSection(item.key)"
      >
        <component :is="item.icon" :size="14" />{{ item.label }}
      </button>
    </nav>

    <div :key="active + section" class="stack animate-panel">
      <BotConnectionForm
        v-if="bot.status === 'error' && active !== 'system'"
        :key="bot.id"
        :bot="bot"
        :disabled="busy"
        @updated="connectionUpdated"
      />
      <InboxPanel v-if="active === 'inbox'" :bot="bot" :key="bot.id" />
      <InboxSettings v-else-if="active === 'desk'" :bot="bot" :key="bot.id" />

      <template v-else-if="active === 'system' && section === 'stats'">
        <div class="metric-grid">
          <div class="metric">
            <span>今日收到</span><strong>{{ stats?.incoming_today || 0 }}</strong
            ><small>访客消息</small>
          </div>
          <div class="metric">
            <span>今日回复</span><strong>{{ stats?.outgoing_today || 0 }}</strong
            ><small>人工回复</small>
          </div>
          <div class="metric">
            <span>累计访客</span><strong>{{ stats?.users || 0 }}</strong
            ><small>所有对话</small>
          </div>
          <div class="metric">
            <span>今日活跃</span><strong>{{ stats?.active_users_today || 0 }}</strong
            ><small>活跃访客</small>
          </div>
        </div>
        <MessageTrend :daily="stats?.daily ?? []" />
      </template>

      <template v-else-if="active === 'system' && section === 'general'">
        <div class="grid lg:grid-cols-2 gap-5 items-start miniapp-stack">
          <div class="stack">
            <BotConnectionForm open :key="bot.id" :bot="bot" :disabled="busy" @updated="connectionUpdated" />
            <form v-if="initialGeneral" class="panel" @submit.prevent="saveGeneral">
              <div class="panel-heading">
                <div>
                  <h2>基础与欢迎语</h2>
                  <p>设置访客发送 /start 或 /help 时收到的回复，以及机器人时区。</p>
                </div>
                <button class="btn primary" :disabled="busy"><Save :size="15" />保存设置</button>
              </div>
              <div class="form-grid">
                <label class="field full"
                  >默认欢迎语<textarea
                    v-model="general.default_message"
                    placeholder="留空恢复默认欢迎语"
                  ></textarea>
                </label>
                <label class="field"
                  >时区<select v-model="general.time_zone">
                    <option v-for="zone in timeZones" :key="zone">{{ zone }}</option>
                  </select></label
                >
                <label class="field"
                  >封禁访客自动回复<select v-model="general.blocked_user_reply_enabled">
                    <option value="enable">启用</option>
                    <option value="disable">停用</option>
                  </select></label
                >
                <label class="field full"
                  >封禁回复文案<textarea v-model="general.blocked_user_reply_message"></textarea>
                </label>
                <label class="field">TGuard API 地址<input v-model="general.tguard_api_url" type="url" /></label>
                <label class="field"
                  >TGuard API 密钥<input v-model="general.tguard_api_key" type="password"
                /></label>
              </div>
            </form>
            <div v-else-if="busy" class="loading">正在读取基础设置…</div>
            <button v-else class="btn" @click="run(loadTab)">重新读取基础设置</button>
          </div>
          <div class="stack">
            <BackupPanel :bot="bot" />
            <BotMaintenance open :bot="bot" :disabled="busy" />
          </div>
        </div>
      </template>

      <template v-else-if="active === 'captcha'">
        <CaptchaPanel
          v-if="captcha"
          :key="bot.id"
          :bot-id="bot.id"
          :settings="captcha"
          :disabled="busy"
          @reload="run(loadTab)"
          @save="save('/captcha', $event)"
        />
        <div v-else-if="busy" class="loading">正在读取验证设置…</div>
        <button v-else class="btn" @click="run(loadTab)">重新读取验证设置</button>
      </template>

      <AiPanel v-else-if="active === 'ai'" :key="bot.id" :bot-id="bot.id" />

      <div v-else-if="active === 'rules' && section === 'permissions'" class="stack">
        <form class="panel" @submit.prevent="save('/permissions', permissions)">
          <div class="panel-heading">
            <div>
              <h2>媒体权限</h2>
              <p>设置访客默认可以发送的内容类型。</p>
            </div>
            <button class="btn primary" :disabled="busy"><Save :size="15" />保存设置</button>
          </div>
          <div class="form-grid">
            <label
              v-for="(label, key) in {
                photo: '图片',
                sticker: '贴纸',
                video: '视频',
                voice: '语音',
                file: '文件',
                link: '链接',
                username: '用户名',
              }"
              :key="key"
              class="field"
              >{{ label }}
              <select v-model="permissions.defaults[key]">
                <option value="enable">允许</option>
                <option value="disable">禁止</option>
              </select>
            </label>
            <label class="field"
              >权限拦截时回复<select v-model="permissions.permission_restricted_reply_enabled">
                <option value="enable">启用</option>
                <option value="disable">停用</option>
              </select></label
            >
            <label class="field full"
              >权限拦截回复<textarea v-model="permissions.permission_restricted_reply_message"></textarea>
            </label>
          </div>
        </form>
        <KeywordPanel :key="bot.id" :bot-id="bot.id" />
      </div>
      <ReplyPanel
        v-else-if="active === 'rules' && (section === 'auto' || section === 'templates')"
        :bot-id="bot.id"
        :key="bot.id + ':' + section"
        :automatic="section === 'auto'"
      />
      <template v-else-if="active === 'rules' && section === 'visitors'">
        <VisitorPanel :bot="bot" :key="bot.id" />
        <BroadcastPanel
          :key="bot.id"
          :bot="bot"
          :disabled="busy"
          v-model:task="broadcastTask"
          @failed="run(loadBot)"
        />
      </template>
    </div>
  </div>
  <div v-else-if="error" class="notice error" role="alert">{{ error }}</div>
  <div v-else class="loading">正在加载机器人…</div>
</template>
