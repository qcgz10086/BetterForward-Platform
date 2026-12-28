export interface User {
  id: number
  username: string | null
  display_name: string
  role: 'admin' | 'user'
  max_bots: number
  bot_count: number
  tg_user_id: number | null
  tg_username: string | null
  is_active: number
}
export interface PublicConfig {
  registration_mode: 'invite_only' | 'open' | 'closed'
  master_bot_username: string | null
  tg_login_enabled: boolean
  telegram_https_configured: boolean
}
export interface Stats {
  pending: number
  blocked_today: number
  presence: 'online' | 'busy' | 'offline'
  moderation: boolean
  translation: boolean
  users: number
  incoming_today: number
  outgoing_today: number
  active_users_today: number
  new_users_today: number
  banned_users: number
  verified_users: number
  daily: { day: string; incoming: number; outgoing: number; blocked: number }[]
}
export interface Bot {
  relay_owner?: number | null
  panel_only: number
  id: number
  bot_uid: string
  tg_bot_id: number
  tg_bot_username: string
  tg_bot_name: string
  language: string
  group_id: number | null
  group_title: string | null
  tg_api_url: string
  is_enabled: number
  status: string
  status_message: string | null
  token_mask: string
  stats?: Stats
}
export interface Candidate {
  chat_id: number
  chat_title: string
  is_forum: number
  can_manage_topics: number
  can_delete_messages: number
}
export interface CaptchaSettings {
  methods: string[]
  captcha_verification_days: number
  qa: { id?: number; question: string; answers: string[] }[]
  sticker: { mode: 'any' | 'match'; file_id: string | null; file_unique_id: string | null }
  tguard_ready: boolean
}
export interface BroadcastTask {
  task_id: string
  status: string
  sent: number
  total: number
  failed: number
  skipped: number
}
