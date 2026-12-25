<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Send, ArrowUpRight } from 'lucide-vue-next'
import { api, ApiError } from '../api/client'
import TelegramWidget from '../components/TelegramWidget.vue'
import { useAuth } from '../stores/auth'
import { isTMA, inviteCode, webApp } from '../env/tma'
import { useFeedback } from '../composables/feedback'
const props = defineProps<{ preview?: boolean }>()
const auth = useAuth()
const route = useRoute()
const router = useRouter()
const { busy, error, run } = useFeedback()
const register = ref(false)
const pendingWidget = ref<Record<string, unknown> | null>(null)
const form = reactive({
  username: '',
  password: '',
  display_name: '',
  invite_code: auth.inviteRequired ? '' : inviteCode(),
})
const telegramId = webApp()?.initDataUnsafe?.user?.id
const linking = ref(false)
function toggleBinding() {
  linking.value = !linking.value
  form.password = ''
  error.value = ''
}
async function submit() {
  if (props.preview) return
  await run(async () => {
    if (linking.value) {
      try {
        await auth.bindExistingAccount(form.username, form.password)
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) throw new Error('Telegram 登录已失效，请重新打开小程序')
        throw e
      } finally {
        form.password = ''
      }
    } else if (isTMA.value) await auth.telegramLogin(form.invite_code)
    else if (pendingWidget.value)
      auth.accept(
        await api('/api/auth/tg-widget', 'POST', { tg_data: pendingWidget.value, invite_code: form.invite_code }),
      )
    else auth.accept(await api('/api/auth/' + (register.value ? 'register' : 'login'), 'POST', form))
    const destination =
      typeof route.query.next === 'string' &&
      route.query.next.startsWith('/') &&
      !route.query.next.startsWith('//')
        ? route.query.next
        : '/'
    router.replace(destination)
  })
}
async function onTelegramAuth(data: Record<string, unknown>) {
  try {
    auth.accept(await api('/api/auth/tg-widget', 'POST', { tg_data: data, invite_code: form.invite_code }))
    router.replace('/')
  } catch (e) {
    if (e instanceof ApiError && e.needsInvite) {
      pendingWidget.value = data
      auth.inviteRequired = true
      form.invite_code = ''
      error.value = e.status === 428 ? '' : e.message
    } else error.value = (e as Error).message
  }
}
</script>
<template>
  <div :class="{ 'auth-page': !preview }" :inert="preview">
    <section class="auth-form panel" :class="preview ? '!border-0 !shadow-none' : 'animate-modal'">
      <div class="flex gap-2.5 items-center mb-5">
        <div class="size-9 bg-tg-600 grid place-items-center text-white rounded-xl"><Send :size="16" /></div>
        <div>
          <strong>BetterForward Platform</strong>
          <p class="text-[11px] text-slate-400">Telegram 双向转发与收件箱托管平台</p>
        </div>
      </div>
      <h1>
        {{
          linking
            ? '绑定已有账号'
            : auth.inviteRequired
              ? '输入邀请码'
              : isTMA
                ? '连接你的工作空间'
                : register
                  ? '创建账户'
                  : '欢迎回来'
        }}
      </h1>
      <p v-if="linking">
        输入网页登录信息，将账号与当前 Telegram 用户（ID {{ telegramId }}）绑定。下次可直接打开控制台。
      </p>
      <p v-else-if="auth.inviteRequired">
        新用户请输入邀请码。<template v-if="isTMA && telegramId">已有网页账号可直接绑定。</template>
      </p>
      <p v-else>登录，开始管理你的机器人和消息。</p>
      <div v-if="error || (!linking && auth.error)" class="notice error mb" role="alert">
        {{ error || auth.error }}
      </div>
      <form @submit.prevent="submit">
        <template v-if="linking || (!isTMA && !pendingWidget)">
          <label v-if="register" class="field"
            >显示名称<input v-model="form.display_name" autocomplete="name" placeholder="如何称呼你"
          /></label>
          <label class="field"
            >用户名<input
              v-model="form.username"
              required
              minlength="3"
              autocomplete="username"
              placeholder="输入用户名"
          /></label>
          <label class="field"
            >密码<input
              v-model="form.password"
              required
              :minlength="register ? 8 : 1"
              type="password"
              :autocomplete="register ? 'new-password' : 'current-password'"
              placeholder="输入密码"
          /></label>
        </template>
        <label
          v-if="!linking && (auth.inviteRequired || (register && auth.config.registration_mode === 'invite_only'))"
          class="field"
        >
          邀请码<input v-model="form.invite_code" required autocomplete="off" placeholder="INV-XXXXXXXX" />
        </label>
        <button class="btn primary" :disabled="busy">
          {{
            busy
              ? '正在连接…'
              : linking
                ? '确认绑定并登录'
                : auth.inviteRequired
                  ? '验证并进入'
                  : isTMA
                    ? '使用 Telegram 登录'
                    : register
                      ? '创建账户'
                      : '登录控制台'
          }}
          <ArrowUpRight :size="15" />
        </button>
      </form>
      <button v-if="isTMA && telegramId" class="btn link mt" :disabled="busy" @click="toggleBinding">
        {{ linking ? (auth.inviteRequired ? '返回邀请码登录' : '返回 Telegram 登录') : '绑定已有账号' }}
      </button>
      <template v-if="!isTMA">
        <p
          v-if="auth.config.registration_mode !== 'closed' && !pendingWidget"
          class="mt muted"
          style="font-size: 12px"
        >
          {{ register ? '已有账户？' : '还没有账户？' }}
          <button
            class="btn link"
            @click="register = !register; error = ''"
          >
            {{ register ? '登录' : '注册账户' }}
          </button>
        </p>
        <template v-if="!preview && auth.config.tg_login_enabled && auth.config.master_bot_username && !pendingWidget">
          <div class="divider">通过 Telegram 继续</div>
          <TelegramWidget :username="auth.config.master_bot_username" @authorized="onTelegramAuth" />
        </template>
      </template>
    </section>
  </div>
</template>
