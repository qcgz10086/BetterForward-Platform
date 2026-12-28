import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api, ApiError } from '../api/client'
import { isTMA, webApp, inviteCode } from '../env/tma'
import type { User, PublicConfig } from '../types'

export const useAuth = defineStore('auth', () => {
  const user = ref<User | null>(null)
  const config = ref<PublicConfig>({registration_mode: 'closed', master_bot_username: null, tg_login_enabled: false, telegram_https_configured: false})
  const inviteRequired = ref(false)
  const error = ref('')
  function accept(result: {access_token: string; user: User}) {
    localStorage.setItem('bf-token', result.access_token)
    user.value = result.user
    inviteRequired.value = false
  }
  async function telegramLogin(invite = inviteCode()) {
    try {accept(await api('/api/auth/tma', 'POST', {init_data: webApp()?.initData, invite_code: invite})); error.value = ''}
    catch (e) {
      inviteRequired.value = e instanceof ApiError && e.needsInvite
      error.value = e instanceof ApiError && e.status === 428 ? '' : (e as Error).message
      throw e
    }
  }
  async function bindExistingAccount(username: string, password: string) {
    const initData = webApp()?.initData
    if (!isTMA.value || !initData) throw new Error('请重新打开 Telegram 小程序')
    const login = await api('/api/auth/login', 'POST', {username, password}).catch(e => {
      if (e instanceof ApiError && e.status === 401) throw new Error('用户名或密码错误，请重试')
      throw e
    })
    // Keep this login out of the shared session until Telegram confirms the binding.
    const linked = await api<User>('/api/auth/bind-tg', 'POST', {init_data: initData}, false, login.access_token)
    accept({access_token: login.access_token, user: linked})
    error.value = ''
  }
  async function bootstrap() {
    try {
      config.value = await api('/api/auth/public-config')
      if (localStorage.getItem('bf-token')) {
        try {user.value = await api('/api/auth/me', 'GET', undefined, false)} catch {localStorage.removeItem('bf-token')}
      }
      if (isTMA.value && (!user.value || user.value.tg_user_id !== webApp()?.initDataUnsafe.user?.id)) {
        user.value = null
        localStorage.removeItem('bf-token')
        await telegramLogin()
      }
    } catch (e) {if (!(e instanceof ApiError && e.status === 428)) error.value = (e as Error).message}
  }
  async function refresh() {user.value = await api('/api/auth/me')}
  function logout() {
    if (import.meta.env.VITE_CLOUDFLARE) void api('/api/auth/logout','POST',undefined,false).catch(() => {})
    localStorage.removeItem('bf-token')
    user.value = null
  }
  return {user, config, inviteRequired, error, accept, bootstrap, telegramLogin, bindExistingAccount, refresh, logout}
})
