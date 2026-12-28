<script setup lang="ts">
import {reactive, ref} from 'vue'
import {Upload} from 'lucide-vue-next'
import {api} from '../api/client'
import {useFeedback} from '../composables/feedback'
import type {Bot, User} from '../types'
import StatusBadge from './StatusBadge.vue'
declare global { interface Window { convertSnapshot?: (form: FormData) => Promise<void> } }

const props = defineProps<{restore?: boolean}>()
const cloudflare = import.meta.env.VITE_CLOUDFLARE
const emit = defineEmits<{imported: []}>()
const {busy, error, run} = useFeedback()
const form = reactive({owner_id: '', group_id: '', language: 'zh_CN', token: ''})
const users = ref<User[]>([])
const imported = ref<Bot>()
const files = ref<HTMLFormElement>()
const query = ref('')
const started = ref(false)
async function findUsers() {
  await run(async () => {
    users.value = (await api<User[]>('/api/admin/users?limit=200&q=' + encodeURIComponent(query.value.trim())))
      .filter(user => user.is_active)
    form.owner_id = ''
    started.value = true
  })
}
async function submit() {
  if (!files.value || !form.owner_id) return
  const data = new FormData(files.value)
  const database = data.get('database')
  const keywords = data.get('keywords')
  imported.value = undefined
  await run(async () => {
    if (props.restore) {
      const backup = data.get('backup')
      if (!(backup instanceof File) || !backup.size || backup.size > 131 * 1024 * 1024) {
        throw new Error('请选择单机器人 .bfb 备份，最大 131 MiB')
      }
      data.set('token', form.token)
      data.set('owner_id', form.owner_id)
      await window.convertSnapshot?.(data)
      imported.value = await api<Bot>('/api/admin/restore-bot', 'POST', data)
    } else {
      if (!(database instanceof File) || !database.size || database.size > 128 * 1024 * 1024) {
        throw new Error('请选择非空的 SQLite 快照，最大 128 MiB')
      }
      if (!(keywords instanceof File) || !keywords.name) data.delete('keywords')
      else if (!keywords.size || keywords.size > 2 * 1024 * 1024) throw new Error('请选择非空的垃圾词文件，最大 2 MiB')
      for (const [key, value] of Object.entries(form)) data.set(key, value)
      await window.convertSnapshot?.(data)
      imported.value = await api<Bot>('/api/admin/import-legacy', 'POST', data)
    }
    form.token = ''
    form.group_id = ''
    form.owner_id = ''
    form.language = 'zh_CN'
    files.value?.reset()
    emit('imported')
  }, props.restore ? '机器人数据已恢复，请检查运行状态' : '单机数据已导入')
}
</script>

<template>
  <details class="panel mt" @toggle="!started && !busy && findUsers()">
    <summary>{{ restore ? '恢复机器人备份' : '导入单机数据' }}</summary>
    <p v-if="restore" class="notice mt mb">请先暂停旧平台上的机器人。恢复后将沿用原收件方式和语言，接管该机器人的 Webhook。已托管的机器人不会被覆盖。整站备份请按上方说明在新服务器恢复。</p>
    <p v-else class="notice mt mb">请先停止原机器人的轮询，使用 SQLite 备份命令生成快照。填写原机器人的 Token 和原群 ID，导入后平台会接管转发。</p>
    <p v-if="cloudflare" class="notice mt mb">Cloudflare 版按转换后的 JSON 快照计算大小，上限为 14 MiB。</p>
    <form class="row mb" @submit.prevent="findUsers">
      <input v-model="query" class="search-input" aria-label="搜索归属用户" placeholder="搜索用户名或显示名称" />
      <button class="btn" :disabled="busy">查找用户</button>
    </form>
    <form ref="files" @submit.prevent="submit">
      <fieldset class="form-grid" :disabled="busy">
        <label class="field">归属用户
          <select v-model="form.owner_id" required>
            <option disabled value="">请选择启用中的用户</option>
            <option v-for="user in users" :key="user.id" :value="String(user.id)">
              {{ user.display_name }} · {{ user.username || 'Telegram' }} · ID {{ user.id }}
            </option>
          </select>
        </label>
        <label v-if="!restore" class="field">机器人语言
          <select v-model="form.language">
            <option value="zh_CN">简体中文</option><option value="en_US">English</option><option value="ja_JP">日本語</option>
          </select>
        </label>
        <label class="field">原 Bot Token
          <input v-model.trim="form.token" type="password" autocomplete="new-password" minlength="8" required />
        </label>
        <template v-if="restore">
          <label class="field">机器人备份文件
            <input name="backup" type="file" accept=".bfb" required />
            <small>选择单个机器人的 .bfb 文件，最大 131 MiB。</small>
          </label>
          <label class="field">备份密码
            <input name="password" type="password" required minlength="10" maxlength="256" autocomplete="off" />
          </label>
          <label class="field full">自定义 Telegram API 地址（可选）
            <input name="tg_api_url" type="url" placeholder="留空使用 Telegram 官方 API" />
          </label>
        </template>
        <template v-else>
        <label class="field">原话题群 ID
          <input v-model.trim="form.group_id" required pattern="-[1-9][0-9]*" placeholder="-100…" />
        </label>
        <label class="field">数据库快照
          <input name="database" type="file" accept=".db,.sqlite,.sqlite3" required />
          <small>storage.db 或备份文件，最大 128 MiB。</small>
        </label>
        <label class="field">垃圾词文件（可选）
          <input name="keywords" type="file" accept=".json" />
          <small>spam_keywords.json，最大 2 MiB。</small>
        </label>
        </template>
      </fieldset>
      <div v-if="error" class="notice error mt" role="alert">{{ error }}</div>
      <div class="form-actions">
        <button class="btn primary" :disabled="busy || !form.owner_id"><Upload :size="16" />{{ restore ? '恢复并接管' : '导入并接管' }}</button>
      </div>
    </form>
    <div v-if="imported" class="notice mt">
      @{{ imported.tg_bot_username }} <StatusBadge :status="imported.status" />
      <p v-if="imported.status_message">{{ imported.status_message }}</p>
      <RouterLink :to="'/bots/' + imported.id" class="btn link">{{ restore ? '查看恢复结果' : '查看导入结果' }}</RouterLink>
    </div>
  </details>
</template>

<style scoped>
summary {cursor: pointer; font-size: 15px; font-weight: 600}
fieldset, input, select {min-width: 0}
input[type=file]::file-selector-button {color: var(--accent); margin-right: 12px; cursor: pointer}
</style>
