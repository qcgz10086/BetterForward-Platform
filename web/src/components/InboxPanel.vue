<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useWorkspace } from '../stores/workspace'
import InboxVisitor from './InboxVisitor.vue'
import { ArrowLeft, PanelRight, CheckCheck, Inbox, Image, Link, RefreshCw, Search, Send, ShieldCheck } from 'lucide-vue-next'
import { api, loadPhoto } from '../api/client'
import { useFeedback } from '../composables/feedback'
import type { Bot } from '../types'

interface Entry {
  status?: string
  id: number
  uid: number
  name: string
  username?: string
  note?: string
  origin: string
  kind: string
  attached: boolean
  nickname?: string
  bio?: string
  color?: string
  body: string
  translation?: string
  links: string[]
  photo: boolean
  created: number
  edited?: number
  reason?: string
  revision: number
  pending?: boolean
  banned?: boolean
}
interface Page {
  items: Entry[]
  more: boolean
  scope: number
  holds: number
  pending?: number
}
const props = defineProps<{ bot: Bot }>()
const base = '/api/bots/' + props.bot.id + '/inbox'
const scope = props.bot.group_id ?? 0
const modes = [
  { id: 'all', name: '会话', icon: Inbox },
  { id: 'hold', name: '拦截箱', icon: ShieldCheck },
  { id: 'photos', name: '图片', icon: Image },
  { id: 'links', name: '链接', icon: Link },
]
const labels: Record<string, string> = {
  panel: '面板回复',
  group: '群内回复',
  template: '快捷模板',
  auto: '自动回复',
}
const kinds: Record<string, string> = {
  photo: '图片',
  sticker: '贴纸',
  video: '视频',
  voice: '语音',
  document: '文件',
  audio: '音频',
  animation: '动图',
  contact: '联系人',
}
const mode = ref('all')
const route = useRoute()
const pendingCount = ref(0)
const pending = ref(route.query.pending === '1')
const work = useWorkspace()
const profile = ref(false)
const sentId = ref<number>()
const templates = ref<{ id: number; content: string }[]>([])
async function loadTemplates() {
  try {
    templates.value = await api('/api/bots/' + props.bot.id + '/templates')
  } catch {
    templates.value = []
  }
}
function insertTemplate(event: Event) {
  const field = event.target as HTMLSelectElement
  if (selected.value && field.value)
    trackDraft(selected.value.uid, ((drafts.value[selected.value.uid] || '') + field.value).slice(0, 4096))
  field.value = ''
}
const selected = ref<Entry>()
const people = ref<Entry[]>([])
const records = ref<Entry[]>([])
const holds = ref(0)
const offset = ref(0)
const more = ref(false)
const older = ref(false)
const history = ref<HTMLElement>()
const q = ref('')
const filter = ref('')
const loading = ref(false)
const failure = ref('')
const notice = ref('')
const drafts = ref<Record<number, string>>({})
const draftThrough: Record<number, number> = {}
let photoThrough = 0
function visibleThrough() {
  return records.value[0]?.id ?? 0
}
function trackDraft(uid: number, text: string) {
  if (text.trim()) draftThrough[uid] ??= visibleThrough()
  else delete draftThrough[uid]
  drafts.value[uid] = text
}
const { busy, error, run } = useFeedback()
const dialog = ref<HTMLDialogElement>()
const image = ref('')
const upload = ref<HTMLInputElement>()
const attachment = ref<File>()
function chooseFile() {
  const file = upload.value?.files?.[0]
  if (upload.value) upload.value.value = ''
  if (!file) return
  if (file.size > 10 * 1024 * 1024) {
    error.value = '图片不能超过 10 MiB'
    return
  }
  photoThrough = visibleThrough()
  attachment.value = file
}
const chat = computed(() => mode.value === 'all' && !!selected.value)
const display = computed(() => (chat.value ? [...records.value].reverse() : records.value))
const name = (r: Entry) => r.note || r.nickname || r.name || r.username || String(r.uid)
const time = (r: Entry) =>
  new Date(r.created * 1000).toLocaleString('zh-CN', {
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
const link = (url: string) =>
  /^https?:\/\//i.test(url) ? url : /^[a-z0-9.-]+\.[a-z]{2,}(\/|$)/i.test(url) ? 'https://' + url : ''
const cloudflare = import.meta.env.VITE_CLOUDFLARE
let timer: ReturnType<typeof setTimeout>
let interval = 5000
let version = ''
let lastView = ''
type Sync = {version: string} & ({unchanged: true} | {unchanged?: false, contacts: Page, page: Page, pending: number})
function schedule() {
  clearTimeout(timer)
  if (unloaded || (cloudflare && document.hidden)) return
  timer = setTimeout(() => {
    if (!document.hidden && !busy.value && !loading.value) void refresh(false, true)
    else schedule()
  }, interval)
}
function visibility() {
  clearTimeout(timer)
  if (document.hidden) return
  interval = 5000
  if (!busy.value && !loading.value) void refresh(false, true)
  else schedule()
}
function focusInbox() {
  if (pendingCount.value && !loading.value && !busy.value) visibility()
}
let delay: ReturnType<typeof setTimeout>
let generation = 0
let unloaded = false
async function refresh(append = false, silent = false) {
  const turn = ++generation
  const el = history.value
  const height = el?.scrollHeight || 0
  const pinned = !el || el.scrollTop + el.clientHeight >= height - 56
  loading.value = true
  try {
    const list = new URLSearchParams({
      pending: String(pending.value),
      q: filter.value.trim(),
      offset: String(offset.value),
    })
    const params = new URLSearchParams({ kind: mode.value, q: q.value.trim() })
    if (chat.value) params.set('uid', String(selected.value!.uid))
    if (append && records.value.length) params.set('before', String(records.value[records.value.length - 1].id))
    let contacts: Page, page: Page
    if (cloudflare) {
      params.set('scope', String(scope))
      params.set('filter', filter.value.trim())
      params.set('pending', String(pending.value))
      params.set('offset', String(offset.value))
      const view = params.toString()
      if (silent && version && view === lastView) params.set('since', version)
      const result = await api<Sync>(base + '/sync?' + params)
      if (unloaded || turn !== generation) return
      if (result.unchanged) {
        const stats = work.bots.find(bot => bot.id === props.bot.id)?.stats
        if (stats) stats.pending = pendingCount.value
        interval = Math.min(30000, interval * 2)
        failure.value = ''
        return
      }
      interval = 5000
      if (!append) {
        version = result.version
        lastView = view
      }
      contacts = result.contacts
      page = result.page
      contacts.pending = result.pending
    } else {
      ;[contacts, page] = await Promise.all([
        api<Page>(base + '?' + list),
        api<Page>(base + '/messages?' + params),
      ])
    }
    if (unloaded || turn !== generation) return
    if (contacts.scope !== scope || page.scope !== scope) throw new Error('收件方式已更改，请刷新页面')
    const stats = work.bots.find(bot => bot.id === props.bot.id)?.stats
    if (contacts.pending !== undefined) {
      pendingCount.value = contacts.pending
      if (stats) stats.pending = contacts.pending
    }
    people.value = contacts.items
    more.value = contacts.more
    holds.value = contacts.holds
    const current = people.value.find((r) => r.uid === selected.value?.uid)
    if (current) selected.value = current
    else if (pending.value && chat.value && page.items.some(r => r.uid === selected.value?.uid && r.banned))
      return change('all')
    if (silent && records.value.length > 50 && page.more && page.items.length) {
      const last = page.items[page.items.length - 1].id
      const overlap = records.value.some((r) => r.id === last)
      records.value = overlap ? [...page.items, ...records.value.filter((r) => r.id < last)] : page.items
      if (!overlap) older.value = true
    } else {
      older.value = page.more
      records.value = append ? [...records.value, ...page.items] : page.items
    }
    failure.value = ''
    await nextTick()
    if (chat.value && history.value) {
      if (append) history.value.scrollTop = history.value.scrollHeight - height
      else if (!silent || pinned) history.value.scrollTop = history.value.scrollHeight
    }
  } catch (e) {
    if (turn === generation) {
      failure.value = (e as Error).message
      if (cloudflare) interval = Math.min(30000, interval * 2)
    }
  } finally {
    if (turn === generation) {
      loading.value = false
      schedule()
    }
  }
}
function markAllRead() {
  return run(async () => {
    await api(base + '/read-all', 'POST', { scope })
    offset.value = 0
    await refresh()
  }, '当前收件箱已全部标为已读')
}
function visitorUpdated(banned?: boolean) {
  if (banned !== undefined) {
    if (selected.value) selected.value.banned = banned
    if (!cloudflare) void work.reload()
    if (banned && pending.value) return change('all')
  }
  void refresh()
}
function change(id: string, row?: Entry) {
  if (!row) profile.value = false
  sentId.value = undefined
  mode.value = id
  selected.value = row
  attachment.value = undefined
  notice.value = error.value = ''
  records.value = []
  q.value = ''
  older.value = false
  void refresh()
}
watch([pending, filter, q], () => {
  clearTimeout(delay)
  offset.value = 0
  delay = setTimeout(() => refresh(), 250)
})
function send() {
  if (props.bot.status !== 'running' || selected.value?.banned) return
  const uid = selected.value?.uid
  if (!uid || busy.value || (!attachment.value && !drafts.value[uid]?.trim())) return
  const file = attachment.value
  if (file)
    return run(async () => {
      const body = new FormData()
      body.set('image', file)
      body.set('scope', String(scope))
      body.set('through', String(photoThrough))
      await api(base + '/send-photo/' + uid, 'POST', body)
      if (file === attachment.value) attachment.value = undefined
      await afterSend(uid)
    })
  const text = drafts.value[uid]
  const through = draftThrough[uid] ?? visibleThrough()
  return run(async () => {
    const result = await api(base + '/reply/' + uid, 'POST', { scope, text, through })
    if (drafts.value[uid] === text) {
      delete drafts.value[uid]
      delete draftThrough[uid]
    }
    if (selected.value?.uid === uid) notice.value = result.warning || ''
    await afterSend(uid)
  })
}
async function afterSend(uid: number) {
  await refresh()
  if (!cloudflare) void work.reload()
  if (uid === selected.value?.uid) sentId.value = records.value.find((r) => r.origin === 'panel')?.id
}
function decide(r: Entry, action: string) {
  return run(
    async () => {
      await api(base + '/review/' + r.id, 'POST', { scope, revision: r.revision, action })
      await refresh()
      if (!cloudflare) void work.reload()
    },
    action === 'release' ? '消息已放行' : '已记录本地训练样本',
  )
}
function preview(r: Entry) {
  return run(async () => {
    const file = await loadPhoto(base + '/photos/' + r.id)
    if (unloaded) return
    if (!r.photo) {
      const a = document.createElement('a')
      a.href = URL.createObjectURL(file)
      const types: Record<string, string> = {
        audio: 'mp3',
        video: 'mp4',
        voice: 'ogg',
        animation: 'mp4',
        sticker: 'webp',
      }
      a.download = 'telegram-' + r.id + '.' + (types[r.kind] || 'bin')
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 30000)
      return
    }
    image.value = URL.createObjectURL(file)
    dialog.value?.showModal()
  })
}
function releaseImage() {
  if (image.value) URL.revokeObjectURL(image.value)
  image.value = ''
}
onMounted(() => {
  const visitor = Number(route.query.visitor)
  if (import.meta.env.VITE_CLOUDFLARE && Number.isSafeInteger(visitor) && visitor > 0) {
    void api<Page>(base + '?uid=' + visitor).then(page => change('all', page.items[0])).catch(() => refresh())
  } else void refresh()
  void loadTemplates()
  document.addEventListener('visibilitychange', visibility)
  window.addEventListener('focus', focusInbox)
})
onUnmounted(() => {
  unloaded = true
  clearTimeout(timer)
  document.removeEventListener('visibilitychange', visibility)
  window.removeEventListener('focus', focusInbox)
  clearTimeout(delay)
  releaseImage()
})
</script>
<template>
  <section class="desk">
    <p v-if="failure || error || notice" role="alert" class="notice error">{{ failure || error || notice }}</p>
    <div class="columns" :class="{ opened: chat, inspecting: profile && chat }">
      <aside>
        <div class="tools">
          <div class="grid grid-cols-2 p-1 rounded-xl bg-slate-100 dark:bg-slate-800 text-xs font-semibold">
            <button
              v-for="m in modes.slice(0, 2)"
              :key="m.id"
              class="py-1.5 rounded-lg flex items-center justify-center gap-1.5"
              :class="mode === m.id ? 'bg-white dark:bg-slate-900 shadow-2xs' : 'muted'"
              @click="change(m.id)"
            >
              {{ m.id === 'all' ? '正常会话' : '拦截箱' }}
              <span
                class="rounded-full px-1.5 text-[10px]"
                :class="m.id === 'all' ? 'bg-tg-100 text-tg-700' : 'bg-rose-100 text-rose-700'"
                >{{ m.id === 'all' ? people.length + (more ? '+' : '') : holds }}</span
              >
            </button>
          </div>
          <div class="relative">
            <Search class="absolute left-3 top-2 text-slate-400" :size="14" />
            <input type="search" v-model="filter" aria-label="筛选访客" placeholder="姓名、备注或访客 ID" />
          </div>
          <div class="flex justify-between items-center gap-1 text-[11px]">
            <label class="flex items-center gap-1"><input type="checkbox" v-model="pending" />只看待回复</label>
            <button class="flex gap-1 items-center muted" @click="refresh()" aria-label="刷新收件箱">
              <RefreshCw :size="12" :class="{ 'animate-spin-icon': loading }" />{{ cloudflare ? '立即同步' : '每 5 秒同步' }}
            </button>
          </div>
          <div class="flex items-center gap-4 text-xs muted">
            <button
              v-for="m in modes.slice(2)"
              :key="m.id"
              class="inline-flex items-center gap-1"
              :class="{ 'text-tg-600': mode === m.id }"
              @click="change(m.id)"
            >
              <component :is="m.icon" :size="13" />{{ m.name }}
            </button>
            <button type="button" class="ml-auto inline-flex items-center gap-1 disabled:opacity-50"
              :disabled="busy || loading || !pendingCount" @click="markAllRead"
              title="标记当前收件箱全部待回复会话，包括筛选外的会话，保留聊天记录">
              <CheckCheck :size="14" />全部已读
            </button>
          </div>
        </div>
        <div class="contacts custom-scroll" v-if="mode === 'all'">
          <button
            v-for="r in people"
            :key="r.uid"
            class="person"
            :class="{ chosen: r.uid === selected?.uid }"
            @click="change('all', r)"
          >
            <span
              class="size-9 text-white rounded-full grid place-items-center bg-tg-600 row-span-2 font-semibold"
              >{{ Array.from(name(r))[0] }}</span
            >
            <span class="row between"
              ><strong>{{ name(r) }}</strong
              ><small>{{ time(r) }}</small></span
            >
            <span class="row between"
              ><span>{{ r.body || kinds[r.kind] || r.kind }}</span
              ><b v-if="r.banned">已封禁</b><b v-else-if="r.pending">待回复</b></span
            >
          </button>
          <p v-if="!people.length" class="empty">
            {{ loading ? '读取中…' : pending ? '暂无待回复访客' : '暂无会话' }}
          </p>
        </div>
        <div v-if="mode === 'all' && (offset || more)" class="row between pages">
          <button
            class="btn small"
            :disabled="!offset"
            @click="offset -= 40; refresh()"
          >
            上一页
          </button>
          <button
            class="btn small"
            :disabled="!more"
            @click="offset += 40; refresh()"
          >
            下一页
          </button>
        </div>
      </aside>
      <div class="dialogue">
        <header class="row wrap gap-sm">
          <button v-if="chat" class="icon-btn" aria-label="返回全部会话" @click="change('all')">
            <ArrowLeft :size="17" />
          </button>
          <div v-if="selected">
            <strong>{{ name(selected) }}</strong>
            <small>{{ selected.uid }} {{ selected.username ? '@' + selected.username : '' }}</small>
          </div>
          <strong v-else>{{ mode === 'all' ? '全部记录' : modes.find((m) => m.id === mode)?.name }}</strong>
          <button
            v-if="chat"
            aria-label="访客资料"
            class="icon-btn"
            :aria-expanded="profile"
            @click="profile = !profile"
          >
            <PanelRight :size="16" />
          </button>
          <label class="row"
            ><Search :size="15" /><input
              type="search"
              aria-label="搜索聊天记录"
              v-model="q"
              :placeholder="chat ? '搜索本会话' : '搜索正文、译文或网址'"
          /></label>
        </header>
        <div :key="selected?.uid || mode" class="log custom-scroll animate-panel" ref="history">
          <button v-if="chat && older" class="btn small" :disabled="loading" @click="refresh(true)">
            加载更早的消息
          </button>
          <article
            v-for="r in display"
            :key="r.id"
            :class="{ out: chat && labels[r.origin], 'animate-bubble': r.id === sentId }"
          >
            <div class="row wrap byline">
              <button v-if="!chat && mode !== 'hold'" @click="change('all', r)">
                {{ name(r) }} · {{ r.uid }} ↗
              </button>
              <span v-else
                >{{ labels[r.origin] || name(r) }} <span v-if="mode === 'hold'">· {{ r.uid }}</span></span
              >
              <span v-if="!chat && labels[r.origin]">{{ labels[r.origin] }}</span>
              <small>{{ time(r) }} {{ r.edited ? '· 已编辑' : '' }}</small>
            </div>
            <div class="bubble">
              <b v-if="r.reason">{{ r.reason }}</b>
              <b v-if="r.status === 'failed'">Telegram 同步失败</b>
              <button v-if="r.photo" class="row photo" :disabled="busy" @click="preview(r)">
                <Image :size="17" />查看图片
              </button>
              <button v-else-if="r.attached" class="row photo" :disabled="busy" @click="preview(r)">
                下载{{ kinds[r.kind] || '附件' }}
              </button>
              <small v-else-if="r.kind !== 'text'">[{{ kinds[r.kind] || r.kind }}]</small>
              <p v-if="r.body">{{ r.body }}</p>
              <p v-if="r.translation" class="translated">{{ r.translation }}</p>
              <template v-for="url in r.links.filter((u) => !r.body.includes(u) || mode === 'links')" :key="url">
                <a
                  v-if="link(url) && mode !== 'hold'"
                  :href="link(url)"
                  target="_blank"
                  rel="noopener noreferrer"
                  >{{ url }}</a
                >
                <small v-else>{{ url }}</small>
              </template>
            </div>
            <div class="row actions" v-if="r.origin === 'hold'">
              <button
                class="btn small primary"
                :disabled="busy || bot.status !== 'running'"
                @click="decide(r, 'release')"
              >
                放行
              </button>
              <button class="btn small" :disabled="busy" @click="decide(r, 'spam')">确认广告并移除</button>
            </div>
            <div class="row actions" v-else-if="chat && r.origin === 'in' && r.body">
              <button :disabled="busy" @click="decide(r, 'spam')">标为广告</button>
              <button :disabled="busy" @click="decide(r, 'ham')">标为正常</button>
            </div>
          </article>
          <p v-if="!records.length" class="empty">
            {{ loading ? '读取中…' : q ? '未找到匹配记录' : mode === 'hold' ? '暂时没有拦截的消息' : '暂无记录' }}
          </p>
          <button v-if="!chat && older" class="btn small" :disabled="loading" @click="refresh(true)">
            加载更多
          </button>
        </div>
        <div v-if="selected && templates.length && !attachment" class="px-4 pt-2">
          <select class="text-xs muted" aria-label="插入快捷模板" @change="insertTemplate">
            <option value="">快捷模板</option>
            <option v-for="t in templates" :key="t.id" :value="t.content">{{ t.content.slice(0, 40) }}</option>
          </select>
        </div>
        <form v-if="selected" class="compose" @submit.prevent="send">
          <input type="file" hidden ref="upload" accept="image/png,image/jpeg" @change="chooseFile" />
          <button type="button" class="icon-btn" :disabled="busy" aria-label="选择图片" @click="upload?.click()">
            <Image :size="17" />
          </button>
          <button type="button" class="picked" v-if="attachment" @click="attachment = undefined">
            {{ attachment.name }} ×
          </button>
          <textarea
            v-else
            :value="drafts[selected.uid]"
            @input="trackDraft(selected.uid, ($event.target as HTMLTextAreaElement).value)"
            maxlength="4096"
            aria-label="回复消息"
            rows="2"
            placeholder="输入回复，Ctrl + Enter 发送"
            @keydown.ctrl.enter.prevent="send"
          />
          <button
            class="btn primary"
            :disabled="
              busy ||
              (!attachment && !drafts[selected.uid]?.trim()) ||
              bot.status !== 'running' ||
              !!selected.banned
            "
          >
            <Send :size="15" />{{ selected.banned ? '已封禁' : bot.status === 'running' ? '发送' : '已暂停' }}
          </button>
        </form>
      </div>
      <InboxVisitor
        v-if="selected && profile"
        :key="selected.uid"
        :bot-id="bot.id"
        :person="selected"
        @refresh="visitorUpdated"
        @close="profile = false"
      />
    </div>
    <dialog ref="dialog" @close="releaseImage" @click="dialog?.close()">
      <img v-if="image" :src="image" alt="归档图片" /><button class="btn">关闭图片</button>
    </dialog>
  </section>
</template>
<style scoped>
.picked {
  min-width: 0;
  flex: 1;
  text-align: left;
  overflow-wrap: anywhere;
}
.compose .picked {
  flex-shrink: 1;
}
.desk {
  border: 1px solid var(--border);
  border-radius: 16px;
  background: var(--panel);
  overflow: hidden;
  min-width: 0;
}
header,
.tools,
.compose,
.pages {
  padding: 14px 18px;
  border-bottom: 1px solid var(--border);
}
header label {
  margin-left: auto;
}
.columns {
  display: grid;
  grid-template-columns: minmax(246px, 25%) minmax(0, 1fr);
  height: clamp(600px, 70dvh, 640px);
}
aside,
.dialogue {
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
aside {
  border-right: 1px solid var(--border);
}
.tools {
  display: grid;
  gap: 12px;
}
.contacts,
.log {
  overflow: auto;
  flex: 1;
  overscroll-behavior: contain;
}
.person {
  width: 100%;
  padding: 12px;
  text-align: left;
  grid-template-columns: 36px minmax(0, 1fr);
  align-items: center;
  border-bottom: 1px solid var(--border);
  display: grid;
  gap: 6px;
}
.person:hover,
.chosen {
  background: var(--accent-soft);
}
.person .row,
.person .row > span,
strong {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  min-width: 0;
}
.person .row:last-child,
.byline,
small,
.actions {
  color: var(--muted);
  font-size: 12px;
}
small,
b {
  flex-shrink: 0;
}
b {
  color: var(--accent);
  font-size: 12px;
}
header {
  overflow-wrap: anywhere;
}
header label {
  max-width: 100%;
}
input[type='search'],
textarea {
  min-width: 0;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: var(--panel);
  padding: 9px 12px;
  width: 100%;
  color: var(--text);
}
.log {
  background: var(--bg);
  padding: 16px 20px;
}
.log > button {
  display: block;
  margin: 0 auto;
}
article {
  width: fit-content;
  max-width: 88%;
  margin: 0 0 16px;
  overflow-wrap: anywhere;
}
.out {
  margin-left: auto;
}
.out .byline {
  justify-content: flex-end;
}
.bubble {
  border: 1px solid var(--border);
  border-radius: 16px 16px 16px 3px;
  background: var(--panel);
  padding: 10px 14px;
  line-height: 1.65;
  margin-top: 5px;
}
.out .bubble {
  background: #0088cc;
  color: white;
  border-color: #0088cc;
  border-radius: 16px 16px 3px 16px;
}
.bubble p {
  white-space: pre-wrap;
}
.translated {
  border-top: 1px solid var(--border);
  padding-top: 6px;
  margin-top: 6px;
}
.bubble a,
.photo,
.byline button,
.actions button:hover {
  color: var(--accent);
}
.bubble a,
.bubble small {
  display: block;
}
.bubble a {
  text-decoration: underline;
}
.actions {
  margin-top: 6px;
}
.compose {
  display: flex;
  align-items: end;
  gap: 10px;
  border-top: 1px solid var(--border);
  border-bottom: none;
}
.compose textarea {
  resize: vertical;
  max-height: 180px;
}
.compose button {
  flex-shrink: 0;
}
dialog {
  margin: auto;
  border: 0;
  border-radius: 14px;
  padding: 10px;
  background: var(--panel);
  text-align: center;
}
dialog::backdrop {
  background: #10182099;
}
dialog img {
  max-width: 85vw;
  max-height: 75dvh;
  margin-bottom: 8px;
}
.tools {
  padding: 12px;
  gap: 10px;
}
.tools input[type='search'] {
  padding: 6px 8px 6px 32px;
  font-size: 12px;
  background: var(--bg);
}
.person {
  font-size: 12px;
  column-gap: 10px;
}
.person b {
  color: #d97706;
}
.person small {
  font-size: 10px;
}
header {
  padding: 12px 16px;
  background: var(--bg);
  font-size: 12px;
}
header label {
  max-width: min(190px, 100%);
}
header input[type='search'] {
  padding: 6px 10px;
}
.out .bubble :is(a, small, .photo) {
  color: white;
}
.bubble {
  font-size: 13px;
}
.columns {
  position: relative;
}
.columns.inspecting {
  grid-template-columns: minmax(246px, 25%) minmax(0, 1fr) minmax(235px, 25%);
}
.visitor-card {
  border-left: 1px solid var(--border);
  background: var(--panel);
}
@media (max-width: 1179px) {
  .columns.inspecting {
    grid-template-columns: minmax(246px, 25%) minmax(0, 1fr);
  }
  .visitor-card {
    position: absolute;
    z-index: 2;
    inset: 0 0 0 auto;
    width: min(320px, 100%);
    box-shadow: -10px 0 40px #0f172a16;
  }
}
@media (max-width: 800px) {
  .columns,
  .columns.inspecting {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
  }
  .columns.opened aside {
    display: none;
  }
  .dialogue {
    height: 65dvh;
    min-height: 400px;
  }
  aside {
    max-height: 62dvh;
    border-right: none;
  }
  header label {
    width: 100%;
  }
  .log,
  header,
  .compose {
    padding: 10px;
  }
  .compose {
    gap: 5px;
  }
  .compose .btn {
    padding: 9px;
  }
}
:global(.tma-shell .desk .columns) {
  grid-template-columns: minmax(0, 1fr);
  height: auto;
}
:global(.tma-shell .desk .columns.opened aside) {
  display: none;
}
:global(.tma-shell .desk .dialogue) {
  height: 65dvh;
  min-height: 400px;
}
:global(.tma-shell .desk .visitor-card) {
  position: absolute;
  inset: 0 0 0 auto;
  width: min(320px, 100%);
  z-index: 2;
}
</style>
