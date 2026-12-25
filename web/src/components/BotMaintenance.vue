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
const action = ref<'reset' | 'delete'>()
const confirmation = ref('')
const panel = ref<HTMLDetailsElement>()

function cancel() {
  error.value = ''
  action.value = undefined
  confirmation.value = ''
}

async function submit() {
  const { id, tg_bot_username, status } = props.bot
  if (props.disabled || busy.value) return
  if (action.value === 'reset' && status === 'running') {
    await run(async () => {
      await api('/api/bots/' + id + '/reset-spam-topic', 'POST')
      cancel()
    }, '垃圾消息话题已重建')
  } else if (action.value === 'delete' && confirmation.value === tg_bot_username) {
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
    <div v-if="!action" class="row wrap mt">
      <button
        v-if="bot.group_id && bot.status === 'running'"
        class="btn"
        :disabled="disabled || busy"
        @click="action = 'reset'"
      >
        重建垃圾消息话题
      </button>
      <button class="btn danger" :disabled="disabled || busy" @click="action = 'delete'">移除托管</button>
    </div>
    <ConsoleModal v-else label="机器人维护确认" :busy="busy" @close="cancel" v-slot="{ dismiss }">
      <form class="p-5" @submit.prevent="submit">
        <h2 class="mb-4">{{ action === 'delete' ? '移除托管机器人' : '重建垃圾消息话题' }}</h2>
        <template v-if="action === 'delete'">
          <p class="notice error mb">
            移除 @{{
              bot.tg_bot_username
            }}
            后，将永久删除本平台保存的机器人配置、访客和消息记录。仅注销仍指向此处的 Webhook。此操作无法撤销。
          </p>
          <label class="field"
            >输入 {{ bot.tg_bot_username }} 确认移除
            <input v-model.trim="confirmation" autocomplete="off" required />
          </label>
        </template>
        <p v-else class="notice">即将在 {{ bot.group_title }} 中新建话题。今后识别的垃圾消息将转发到新话题。</p>
        <p v-if="error" class="error-text mt" role="alert">{{ error }}</p>
        <div class="form-actions">
          <button type="button" class="btn" :disabled="busy" @click="dismiss">取消</button>
          <button
            class="btn"
            :class="{ danger: action === 'delete' }"
            :disabled="
              disabled ||
              busy ||
              (action === 'delete' ? confirmation !== bot.tg_bot_username : bot.status !== 'running')
            "
          >
            {{ action === 'delete' ? '确认移除' : '确认重建' }}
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
