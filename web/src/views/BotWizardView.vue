<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ConsoleModal from '../components/ConsoleModal.vue'
import DashboardView from './DashboardView.vue'
import { X, ArrowUpRight, Check, RefreshCw } from 'lucide-vue-next'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'
import BotMaintenance from '../components/BotMaintenance.vue'
import BackupPanel from '../components/BackupPanel.vue'
import BotConnectionForm from '../components/BotConnectionForm.vue'
import { isTMA, webApp, telegramLink } from '../env/tma'
import type { Bot, Candidate } from '../types'
const route = useRoute()
const router = useRouter()
const { busy, error, run } = useFeedback()
const step = ref(1)
const bot = ref<Bot>()
const groups = ref<Candidate[]>([])
const manual = ref(false)
const groupId = ref('')
const checks = ref<Record<string, boolean>>({})
const form = reactive({ token: '', language: 'zh_CN', tg_api_url: '' })
let timer: ReturnType<typeof setInterval> | undefined
const groupLink = computed(
  () =>
    'https://t.me/' +
    bot.value?.tg_bot_username +
    '?startgroup=true&admin=manage_topics+delete_messages+pin_messages',
)
async function create() {
  await run(async () => {
    bot.value = await api('/api/bots', 'POST', form)
    form.token = ''
    step.value = 2
    await candidates()
  }, '机器人已识别')
}
let fetching = false
async function candidates() {
  if (!bot.value || fetching || step.value !== 2 || bot.value.status !== 'pending_group') return
  fetching = true
  try {
    groups.value = await api('/api/bots/' + bot.value.id + '/candidate-groups')
  } finally {
    fetching = false
  }
}
function retryStart() {
  return run(async () => {
    const result = await api<Bot>('/api/bots/' + bot.value!.id + '/toggle', 'POST', { enabled: true })
    bot.value = result
    if (result.status === 'error') throw new Error(result.status_message || '机器人启动失败')
    await candidates()
  })
}
function connectionUpdated(result: Bot) {
  bot.value = result
  if (result.status === 'pending_group') void run(candidates)
}
async function usePanel() {
  await run(async () => {
    const result = await api<Bot>('/api/bots/' + bot.value!.id, 'PUT', { panel_only: true })
    bot.value = result
    if (result.status !== 'running') throw new Error(result.status_message || '请重新启动机器人')
    await router.replace('/bots/' + result.id + '?tab=inbox')
  })
}
async function bind(id: number) {
  await run(async () => {
    bot.value = await api('/api/bots/' + bot.value!.id, 'PUT', { group_id: id })
    step.value = 3
    await diagnose()
  }, '话题群已绑定')
}
async function diagnose() {
  const result = await api('/api/bots/' + bot.value!.id + '/check', 'POST')
  checks.value = result.checks
  bot.value = result
}
const nextAction = () => {
  if (step.value === 1) {
    if (form.token) void create()
  } else if (step.value === 3 && bot.value) router.push('/bots/' + bot.value.id)
}
function syncMainButton() {
  if (!isTMA.value) return
  const button = webApp()?.MainButton
  if (step.value === 2) button?.hide()
  else {
    button?.setText(step.value === 1 ? '识别机器人' : '进入管理面板')
    button?.show()
  }
}
watch(step, syncMainButton)
onMounted(async () => {
  timer = setInterval(() => {
    if (step.value === 2 && !busy.value)
      candidates().catch((e) => {
        error.value = e.message
      })
  }, 3000)
  if (isTMA.value) {
    webApp()?.MainButton.onClick(nextAction)
    syncMainButton()
  }
  if (route.query.resume)
    await run(async () => {
      bot.value = await api('/api/bots/' + Number(route.query.resume))
      step.value = bot.value!.group_id || bot.value!.panel_only ? 3 : 2
      if (step.value === 3) await diagnose()
      else await candidates()
    })
})
onUnmounted(() => {
  clearInterval(timer)
  if (isTMA.value) {
    webApp()?.MainButton.offClick(nextAction)
    webApp()?.MainButton.hide()
  }
})
const checkLabels: Record<string, string> = {
  token: 'Bot Token 有效',
  is_forum: '超级群组已开启话题',
  can_manage_topics: '管理话题权限',
  can_delete_messages: '删除消息权限',
  webhook: 'Webhook 已连接',
}
</script>
<template>
  <DashboardView />
  <ConsoleModal label="接入机器人" :busy="busy" v-slot="{ dismiss }" @close="router.replace('/')">
    <div class="wizard-inner">
      <button class="icon-btn float-right" aria-label="关闭接入窗口" :disabled="busy" @click="dismiss">
        <X :size="18" />
      </button>
      <div class="page-heading">
        <div>
          <div class="eyebrow">CONNECT A BOT</div>
          <h1>接入机器人</h1>
          <p>直接在控制台收件，或同步到 Telegram 话题群。</p>
        </div>
      </div>
      <div class="stepper">
        <div
          v-for="(label, i) in ['识别机器人', '选择收件方式', '完成体检']"
          :key="label"
          class="step"
          :class="{ active: step >= i + 1 }"
        >
          <b>{{ i + 1 }}</b
          >{{ label }}
        </div>
      </div>
      <div v-if="error" class="notice error mb" role="alert">{{ error }}</div>
      <form v-if="step === 1" class="panel" @submit.prevent="create">
        <div class="panel-heading">
          <div>
            <h2>从 Bot Token 开始</h2>
            <p>在 Telegram 中通过 @BotFather 创建机器人，复制 Token 后粘贴到这里。</p>
          </div>
        </div>
        <div class="stack">
          <label class="field"
            >Bot Token<input
              v-model="form.token"
              type="password"
              required
              autocomplete="off"
              placeholder="123456789:AA…" /></label
          ><label class="field"
            >机器人语言<select v-model="form.language">
              <option value="zh_CN">简体中文</option>
              <option value="en_US">English</option>
              <option value="ja_JP">日本語</option></select
            ><small>用于访客提示和群内机器人菜单。</small></label
          >
          <details>
            <summary class="muted" style="font-size: 12px; cursor: pointer">自定义 Telegram API 地址</summary>
            <label class="field mt"
              >API 根地址<input v-model="form.tg_api_url" placeholder="留空使用 Telegram 官方 API" type="url"
            /></label>
          </details>
        </div>
        <div class="form-actions">
          <button class="btn primary" :disabled="busy">
            {{ busy ? '正在识别…' : '下一步' }}<ArrowUpRight :size="15" />
          </button>
        </div>
      </form>
      <section v-if="step === 2" class="panel">
        <h2>@{{ bot?.tg_bot_username }}</h2>
        <div v-if="bot?.status !== 'pending_group'" class="notice error mt">
          {{ bot?.status_message || '机器人已暂停，请启动后继续绑定。' }}
          <button type="button" class="btn" :disabled="busy" @click="retryStart">重新启动</button>
          <BotConnectionForm v-if="bot" class="mt" :bot="bot" :disabled="busy" @updated="connectionUpdated" />
        </div>
        <template v-else>
          <div class="notice mt mb">
            <h3>仅面板收件</h3>
            <p class="mt mb">无需创建群组。访客私信会保存到此机器人的收件箱，可直接在面板回复。</p>
            <button class="btn primary" :disabled="busy" @click="usePanel">启用面板收件</button>
          </div>
          <h3>同步到话题群</h3>
          <p class="muted mt" style="font-size: 12px">
            将机器人加入已开启话题的超级群组，并授予管理话题和删除消息权限。
          </p>
          <div class="tabs mt">
            <button type="button" :class="{ active: !manual }" @click="manual = false">自动感应入群</button
            ><button type="button" :class="{ active: manual }" @click="manual = true">手动输入群 ID</button>
          </div>
          <template v-if="!manual"
            ><button class="btn primary mb" @click="telegramLink(groupLink)">
              在 Telegram 中选择群组<ArrowUpRight :size="15" />
            </button>
            <p class="muted" style="font-size: 11px">页面每 3 秒检测一次入群结果。</p>
            <div v-if="!groups.length" class="empty" style="padding: 35px 15px">
              <RefreshCw :size="24" />
              <p>等待检测到话题群…</p>
            </div>
            <div v-for="group in groups" :key="group.chat_id" class="list-row">
              <div>
                <h3>{{ group.chat_title }}</h3>
                <small
                  >{{ group.chat_id }} ·
                  {{
                    group.is_forum && group.can_manage_topics && group.can_delete_messages
                      ? '权限已齐全'
                      : '请开启话题并补齐管理员权限'
                  }}</small
                >
              </div>
              <button
                class="btn"
                :disabled="busy || !group.is_forum || !group.can_manage_topics || !group.can_delete_messages"
                @click="bind(group.chat_id)"
              >
                确认绑定
              </button>
            </div></template
          >
          <form v-else @submit.prevent="bind(Number(groupId))">
            <label class="field"
              >话题群 ID<input v-model="groupId" required pattern="-100[0-9]+" placeholder="-100…"
            /></label>
            <div class="form-actions"><button class="btn primary" :disabled="busy">验证并绑定</button></div>
          </form></template
        >
      </section>
      <section v-if="step === 3" class="panel">
        <div class="panel-heading">
          <div>
            <h2>检查连接状态</h2>
            <p>{{ bot?.panel_only ? '仅面板收件' : bot?.group_title }} · @{{ bot?.tg_bot_username }}</p>
          </div>
          <button class="icon-btn" aria-label="重新检测" :disabled="busy" @click="run(diagnose)">
            <RefreshCw :size="17" />
          </button>
        </div>
        <div class="checklist">
          <div
            v-for="(label, key) in checkLabels"
            v-show="!bot?.panel_only || key === 'token' || key === 'webhook'"
            :key="key"
            class="list-row"
          >
            <span>{{ label }}</span
            ><Check v-if="checks[key]" :size="18" /><span v-else class="error-text">待处理</span>
          </div>
        </div>
        <p v-if="bot?.status_message" class="notice error mt">{{ bot.status_message }}</p>
        <div class="form-actions">
          <RouterLink class="btn primary" :to="'/bots/' + bot?.id"
            >进入管理面板<ArrowUpRight :size="15"
          /></RouterLink>
        </div>
      </section>
      <BackupPanel v-if="bot && step === 2" :bot="bot" class="mt" />
      <BotMaintenance v-if="bot && step === 2" :bot="bot" :disabled="busy" class="mt" />
    </div>
  </ConsoleModal>
</template>
<style scoped>
.wizard-inner {
  padding: 20px;
}
.wizard-inner > .panel {
  padding: 0;
  box-shadow: none;
  border: 0;
}
</style>
