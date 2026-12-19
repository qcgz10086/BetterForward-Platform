<script setup lang="ts">
import {onMounted, onUnmounted, reactive, ref} from 'vue'
import {Copy, Plus, Ticket} from 'lucide-vue-next'
import {api} from '../../api/client'
import {useFeedback} from '../../composables/feedback'

interface Invite {
  code: string
  note: string | null
  used_count: number
  max_uses: number
  expires_at: number | null
  invite_url: string | null
}
const invites = ref<Invite[]>([])
const form = reactive({count: 1, max_uses: 1, note: '', expires: ''})
const pending = ref('')
const now = ref(Date.now())
const {busy, error, run} = useFeedback()
let timer: ReturnType<typeof setInterval>

function status(invite: Invite) {
  if (invite.expires_at !== null && invite.expires_at * 1000 <= now.value) return '已过期'
  return invite.used_count >= invite.max_uses ? '已用完' : '可使用'
}
async function load() {
  invites.value = await api('/api/admin/invites')
  now.value = Date.now()
}
async function create() {
  await run(async () => {
    const expires_at = form.expires ? Math.floor(new Date(form.expires).getTime() / 1000) : null
    if (expires_at !== null && (!Number.isFinite(expires_at) || expires_at <= Date.now() / 1000)) {
      throw new Error('到期时间需要晚于当前时间')
    }
    const created = await api<Invite[]>('/api/admin/invites', 'POST', {
      count: form.count, max_uses: form.max_uses, note: form.note, expires_at
    })
    invites.value.unshift(...created)
    pending.value = ''
    now.value = Date.now()
  }, '邀请码已生成')
}
async function revoke(code: string) {
  await run(async () => {
    await api('/api/admin/invites/' + encodeURIComponent(code), 'DELETE')
    invites.value = invites.value.filter(item => item.code !== code)
    pending.value = ''
  }, '邀请码已撤销')
}
async function copy(value: string) {
  await run(async () => {
    if (!navigator.clipboard) throw new Error('浏览器无法访问剪贴板，请手动复制邀请码')
    await navigator.clipboard.writeText(value)
  }, '已复制')
}
onMounted(() => {
  void run(load)
  timer = setInterval(() => {now.value = Date.now()}, 15000)
})
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <div class="page-heading"><div><div class="eyebrow">ACCESS CONTROL</div><h1>邀请码</h1><p>生成并管理用户注册入口。</p></div></div>
  <div v-if="error" class="notice error mb" role="alert">{{ error }}</div>
  <div class="detail-grid">
    <form class="panel" @submit.prevent="create">
      <div class="panel-heading"><h2>生成邀请码</h2><Ticket :size="20" class="muted" /></div>
      <div class="form-grid">
        <label class="field">数量<input v-model.number="form.count" required type="number" min="1" max="100" /></label>
        <label class="field">每个邀请码可用次数<input v-model.number="form.max_uses" required type="number" min="1" max="10000" /></label>
        <label class="field full">到期时间（可选）
          <input v-model="form.expires" type="datetime-local" />
          <small>按设备当地时间填写，留空则长期有效。</small>
        </label>
        <label class="field full">备注<input v-model.trim="form.note" maxlength="300" placeholder="例如合作伙伴" /></label>
      </div>
      <div class="form-actions"><button class="btn primary" :disabled="busy"><Plus :size="15" />生成</button></div>
    </form>
    <div class="panel">
      <div class="panel-heading"><h2>使用说明</h2></div>
      <p class="muted help">用户可以在注册时填写邀请码。配置母机器人后，还可以复制邀请链接，打开 Mini App 时会自动填入邀请码。</p>
      <p class="muted help mt">撤销后，邀请码和对应链接立即失效，已注册用户仍可登录。</p>
    </div>
  </div>
  <div class="panel mt">
    <div class="panel-heading"><div class="row"><h2>已生成的邀请码</h2><span class="badge">{{ invites.length }}</span></div>
      <button class="btn small" :disabled="busy" @click="run(load)">刷新</button>
    </div>
    <div v-for="invite in invites" :key="invite.code" class="list-row">
      <div>
        <div class="row wrap"><strong class="mono">{{ invite.code }}</strong>
          <span class="badge" :class="{running: status(invite) === '可使用'}">{{ status(invite) }}</span>
        </div>
        <small>{{ invite.note || '无备注' }} · 已使用 {{ invite.used_count }} / {{ invite.max_uses }}</small>
        <small>{{ invite.expires_at ? new Date(invite.expires_at * 1000).toLocaleString() + ' 到期' : '长期有效' }}</small>
      </div>
      <div v-if="pending === invite.code" class="row wrap gap-sm">
        <span class="error-text">撤销后无法再使用</span>
        <button class="btn small" :disabled="busy" @click="pending = ''">取消</button>
        <button class="btn small danger" :disabled="busy" @click="revoke(invite.code)">确认撤销</button>
      </div>
      <div v-else class="row wrap gap-sm">
        <template v-if="status(invite) === '可使用'">
          <button class="btn small" :disabled="busy" @click="copy(invite.code)"><Copy :size="13" />复制代码</button>
          <button v-if="invite.invite_url" class="btn small" :disabled="busy" @click="copy(invite.invite_url)"><Copy :size="13" />复制链接</button>
        </template>
        <button class="btn small danger" :disabled="busy" @click="pending = invite.code">撤销</button>
      </div>
    </div>
    <p v-if="!invites.length" class="empty">{{ busy ? '正在读取邀请码…' : '还没有邀请码。' }}</p>
  </div>
</template>

<style scoped>
.help {font-size: 12px; line-height: 1.85}
.list-row {flex-wrap: wrap}
.list-row > div {min-width: 0; overflow-wrap: anywhere}
.list-row small {display: block; margin-top: 5px}
input[type=datetime-local] {min-width: 0}
</style>
