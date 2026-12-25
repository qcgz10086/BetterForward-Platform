<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import TelegramWidget from '../components/TelegramWidget.vue'
import { isTMA } from '../env/tma'
import { Save } from 'lucide-vue-next'
import { api } from '../api/client'
import { useAuth } from '../stores/auth'
import { useFeedback } from '../composables/feedback'
const auth = useAuth()
const { busy, error, run } = useFeedback()
const form = reactive({
  display_name: auth.user?.display_name || '',
  username: auth.user?.username || '',
  current_password: '',
  new_password: '',
})
async function save() {
  await run(async () => {
    auth.user = await api('/api/auth/profile', 'PUT', {
      ...form,
      new_password: form.new_password || undefined,
      current_password: form.current_password || undefined,
    })
    form.current_password = ''
    form.new_password = ''
  }, '个人资料已保存')
}
const unlinkPassword = ref('')
const unlinking = ref(false)
async function bind(tg_data: Record<string, unknown>) {
  await run(async () => {
    auth.user = await api('/api/auth/bind-tg', 'POST', { tg_data })
  }, 'Telegram 账号已绑定')
}
async function unlink() {
  await run(async () => {
    auth.user = await api('/api/auth/unbind-tg', 'POST', { current_password: unlinkPassword.value })
    unlinkPassword.value = ''
    unlinking.value = false
  }, 'Telegram 账号已解绑')
}
onMounted(() => run(auth.refresh))
</script>
<template>
  <div class="max-w-2xl mx-auto space-y-5">
    <form class="panel" @submit.prevent="save">
      <div class="flex items-center gap-3 mb-4">
        <div class="size-12 rounded-2xl bg-tg-600 text-white font-bold grid place-items-center text-lg">
          {{ auth.user?.display_name.slice(0, 2).toUpperCase() }}
        </div>
        <div>
          <h3>{{ auth.user?.username || auth.user?.display_name }}</h3>
          <p class="text-xs muted">
            {{ auth.user?.role === 'admin' ? '超级管理员' : '普通用户' }} · 网页登录与密码设置
          </p>
        </div>
      </div>
      <div class="form-grid">
        <label class="field">显示名称<input v-model="form.display_name" required /></label
        ><label class="field"
          >用户名<input v-model="form.username" required minlength="3" autocomplete="username" /></label
        ><label class="field"
          >当前密码<input v-model="form.current_password" type="password" autocomplete="current-password" /><small
            >修改密码时填写。</small
          ></label
        ><label class="field"
          >新密码<input
            v-model="form.new_password"
            type="password"
            minlength="8"
            autocomplete="new-password"
          /><small>至少 8 个字符。</small></label
        >
      </div>
      <p v-if="error" class="error-text mt">{{ error }}</p>
      <div class="form-actions">
        <button class="btn primary" :disabled="busy"><Save :size="15" />保存资料</button>
      </div>
    </form>
    <div class="panel">
      <div class="panel-heading">
        <div>
          <h2>Telegram 绑定与账户状态</h2>
          <p>当前托管平台账户信息。</p>
        </div>
      </div>
      <div class="list-row">
        <span class="muted">账户角色</span
        ><strong>{{ auth.user?.role === 'admin' ? '超级管理员' : '普通用户' }}</strong>
      </div>
      <div class="list-row">
        <span class="muted">已接入机器人</span
        ><strong
          >{{ auth.user?.bot_count }} / {{ auth.user?.role === 'admin' ? '不限' : auth.user?.max_bots }}</strong
        >
      </div>
      <div class="list-row">
        <span class="muted">Telegram 绑定</span
        ><strong>{{
          auth.user?.tg_username ? '@' + auth.user.tg_username : auth.user?.tg_user_id || '未绑定'
        }}</strong>
      </div>
      <template v-if="auth.user?.tg_user_id">
        <form v-if="unlinking" class="stack mt" @submit.prevent="unlink">
          <label class="field"
            >当前网页登录密码<input
              type="password"
              autocomplete="current-password"
              required
              v-model="unlinkPassword"
          /></label>
          <p class="muted">解绑后请用用户名和密码登录。再次使用 Telegram 登录会按注册策略创建独立账户。</p>
          <div class="row">
            <button
              type="button"
              class="btn"
              @click="unlinking = false; unlinkPassword = ''"
            >
              取消
            </button>
            <button class="btn danger" :disabled="busy">确认解绑</button>
          </div>
        </form>
        <button v-else class="btn mt" :disabled="busy" @click="unlinking = true">解绑 Telegram</button>
      </template>
      <template v-else-if="!isTMA && auth.config.tg_login_enabled && auth.config.master_bot_username">
        <p class="muted mt mb">使用 Telegram 登录以绑定当前账户。</p>
        <TelegramWidget :username="auth.config.master_bot_username" @authorized="bind" />
      </template>
    </div>
  </div>
</template>
