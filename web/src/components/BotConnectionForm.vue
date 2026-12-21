<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { Save } from 'lucide-vue-next'
import type { Bot } from '../types'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'

const props = defineProps<{bot: Bot, disabled: boolean}>()
const emit = defineEmits<{updated: [bot: Bot]}>()
const {busy, error, run} = useFeedback()
const panel = ref<HTMLDetailsElement>()
const form = reactive({
  token: '',
  panel: Boolean(props.bot.panel_only),
  language: props.bot.language,
  group: String(props.bot.group_id ?? ''),
  endpoint: props.bot.tg_api_url,
})
const changes = computed(() => ({
  ...(form.token ? {token: form.token} : {}),
  ...(form.language !== props.bot.language ? {language: form.language} : {}),
  ...(form.endpoint !== props.bot.tg_api_url ? {tg_api_url: form.endpoint} : {}),
  ...(form.panel !== Boolean(props.bot.panel_only) ? {panel_only:form.panel} : {}),
  ...(!form.panel && form.group && form.group !== String(props.bot.group_id) ? {group_id: Number(form.group)} : {}),
}))
const changed = computed(() => Object.keys(changes.value).length > 0)

async function saveConnection() {
  if (!changed.value || props.disabled) return
  await run(async () => {
    const result = await api<Bot>('/api/bots/' + props.bot.id, 'PUT', changes.value)
    form.token = ''
    form.panel = Boolean(result.panel_only)
    form.language = result.language
    form.group = String(result.group_id ?? '')
    form.endpoint = result.tg_api_url
    emit('updated', result)
    if (result.status === 'error') throw new Error(result.status_message || '请检查机器人连接')
    if (panel.value) panel.value.open = false
  }, '连接设置已保存')
}
</script>

<template>
  <details ref="panel" class="panel">
    <summary>连接设置</summary>
    <form class="mt" @submit.prevent="saveConnection">
      <div class="form-grid">
        <label class="field">更换 Bot Token
          <input v-model.trim="form.token" type="password" minlength="8" maxlength="256"
                 autocomplete="new-password" :placeholder="bot.token_mask" />
          <small>留空保留当前 Token。新 Token 必须属于同一个机器人。</small>
        </label>
        <label class="field">机器人语言
          <select v-model="form.language">
            <option value="zh_CN">简体中文</option>
            <option value="en_US">English</option>
            <option value="ja_JP">日本語</option>
          </select>
        </label>
        <label class="field" v-if="bot.group_id || bot.panel_only">收件方式
          <select v-model="form.panel"><option :value="true">仅面板收件</option><option :value="false">面板和话题群</option></select>
          <small>切换后使用独立会话列表，切回原方式可查看历史。</small>
        </label>
        <label v-if="!form.panel && (bot.group_id || bot.panel_only)" class="field">话题群 ID
          <input v-model.trim="form.group" required pattern="-[1-9][0-9]*" />
          <small>切换后只显示新群访客，切回原群可恢复历史话题。</small>
        </label>
        <label class="field">Telegram API 地址
          <input v-model.trim="form.endpoint" type="url" placeholder="留空使用 Telegram 官方 API" />
        </label>
      </div>
      <p v-if="error" class="error-text mt" role="alert">{{ error }}</p>
      <div class="form-actions">
        <small v-if="bot.status === 'running'" class="muted">保存会重载机器人，并停止未发完的广播。</small>
        <button class="btn primary" :disabled="!changed || disabled || busy">
          <Save :size="15" />{{ busy ? '正在验证…' : '验证并保存' }}
        </button>
      </div>
    </form>
  </details>
</template>

<style scoped>
summary {cursor: pointer; font-size: 15px; font-weight: 600}
.form-actions {align-items: center; flex-wrap: wrap}
.form-actions small {margin-right: auto}
</style>
