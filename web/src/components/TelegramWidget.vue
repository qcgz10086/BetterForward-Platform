<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { api } from '../api/client'
import { inviteCode } from '../env/tma'

const props = defineProps<{username: string}>()
const emit = defineEmits<{authorized: [data: Record<string, unknown>]}>()
const container = ref<HTMLElement>()
const failed = ref(false)
const invite = inviteCode()
const botUrl = 'https://t.me/' + props.username + (invite ? '?start=inv_' + encodeURIComponent(invite) : '')
const authorize = (data: Record<string, unknown>) => emit('authorized', data)
onMounted(async () => {
  const status = await api<{available: boolean}>('/api/auth/widget-status').catch(() => null)
  if (!container.value) return
  if (!status?.available) {failed.value = true; return}
  window.onTelegramAuth = authorize
  const script = document.createElement('script')
  script.src = 'https://telegram.org/js/telegram-widget.js?22'
  script.async = true
  script.dataset.telegramLogin = props.username
  script.dataset.size = 'large'
  script.dataset.onauth = 'onTelegramAuth(user)'
  script.dataset.requestAccess = 'write'
  script.onerror = () => {failed.value = true}
  container.value?.appendChild(script)
})
onUnmounted(() => {
  if (window.onTelegramAuth === authorize) delete window.onTelegramAuth
})
</script>
<template>
  <div ref="container"></div>
  <template v-if="failed">
    <a class="btn" :href="botUrl" target="_blank" rel="noopener noreferrer">在 Telegram 中打开 @{{ username }}</a>
    <p class="muted mt">进入机器人后，点击「控制台」打开小程序。</p>
  </template>
</template>
