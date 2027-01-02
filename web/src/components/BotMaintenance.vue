<script setup lang="ts">
import ConsoleModal from './ConsoleModal.vue'
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'
import type { Bot } from '../types'

const props = defineProps<{ bot: Bot; disabled: boolean }>()
const router = useRouter()
const { busy, error, run } = useFeedback()
const removing = ref(false)
const confirmation = ref('')
const panel = ref<HTMLDetailsElement>()
const pairing = ref('')
const relay = ref(props.bot.relay_owner)
async function linkRelay(action: 'pair'|'unlink'|'refresh') {
  await run(async () => {
    const base = '/api/bots/' + props.bot.id
    if (action !== 'refresh') pairing.value = (await api(base + '/' + action, 'POST')).url || ''
    relay.value = (await api<Bot>(base)).relay_owner
    if (relay.value) pairing.value = ''
  })
}

function cancel() {
  error.value = ''
  removing.value = false
  confirmation.value = ''
}

async function submit() {
  const { id, tg_bot_username } = props.bot
  if (props.disabled || busy.value) return
  if (removing.value && confirmation.value === tg_bot_username) {
    await run(async () => {
      await api('/api/bots/' + id, 'DELETE')
      await router.replace('/')
    }, '已移除机器人')
  }
}
</script>

<template>
  <details ref="panel" class="panel" @toggle="!panel?.open && cancel()">
    <summary>维护与移除</summary>
    <section v-if="bot.panel_only && relay !== undefined && !removing" class="mt">
      <h3>Telegram 私聊接待</h3>
      <p v-if="relay">已绑定 {{ relay }}，在 Telegram 引用收到的消息即可回复访客。</p>
      <p v-else>用自己的 Telegram 接待账号打开一次性链接并点击「开始」。链接 5 分钟内有效，请勿分享。</p>
      <div class="row wrap mt">
        <button v-if="relay" class="btn" :disabled="busy" @click="linkRelay('unlink')">解除绑定</button>
        <button v-else class="btn" :disabled="busy || bot.status!=='running'" @click="linkRelay('pair')">生成绑定链接</button>
        <a v-if="pairing" :href="pairing" target="_blank" rel="noreferrer" class="btn primary">打开 Telegram</a>
        <button class="btn" :disabled="busy" @click="linkRelay('refresh')">刷新绑定状态</button>
      </div>
      <p v-if="error" class="error-text">{{ error }}</p>
    </section>
    <div v-if="!removing" class="row wrap mt">
      <button class="btn danger" :disabled="disabled || busy" @click="removing = true">移除托管</button>
    </div>
    <ConsoleModal v-else label="机器人维护确认" :busy="busy" @close="cancel" v-slot="{ dismiss }">
      <form class="p-5" @submit.prevent="submit">
        <h2 class="mb-4">移除托管机器人</h2>
        <p class="notice error mb">
          移除 @{{ bot.tg_bot_username }} 后，将永久删除本平台保存的机器人配置、访客和消息记录。仅注销仍指向此处的 Webhook。此操作无法撤销。
        </p>
        <label class="field"
          >输入 {{ bot.tg_bot_username }} 确认移除
          <input v-model.trim="confirmation" autocomplete="off" required />
        </label>
        <p v-if="error" class="error-text mt" role="alert">{{ error }}</p>
        <div class="form-actions">
          <button type="button" class="btn" :disabled="busy" @click="dismiss">取消</button>
          <button class="btn danger" :disabled="disabled || busy || confirmation !== bot.tg_bot_username">
            确认移除
          </button>
        </div>
      </form>
    </ConsoleModal>
  </details>
</template>

<style scoped>
summary {
  cursor: pointer;
  font-size: 15px;
  font-weight: 600;
}
.notice {
  overflow-wrap: anywhere;
}
</style>
