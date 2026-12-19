<script setup lang="ts">
import {nextTick, onMounted, reactive, ref} from 'vue'
import {Users, X} from 'lucide-vue-next'
import {api} from '../api/client'
import {useFeedback} from '../composables/feedback'
import type {Bot} from '../types'

interface Visitor {
  user_id: number
  note: string | null
  tag: string | null
  message_count: number | null
  verified: number
  banned: number
}
type Override = 'allow' | 'deny' | 'inherit'
const permissions = {photo: '图片', sticker: '贴纸', video: '视频', voice: '语音', file: '文件', link: '链接', username: '用户名'}
type Rules = Record<keyof typeof permissions, Override>
const props = defineProps<{bot: Bot}>()
const {busy, error, run} = useFeedback()
const filters = reactive({q: '', banned: '', verified: ''})
const visitors = ref<Visitor[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = 30
const opened = ref<Visitor>()
const panel = ref<HTMLElement>()
const note = ref('')
const rules = ref<Rules>()
const base = '/api/bots/' + props.bot.id + '/visitors'

async function load(next = page.value): Promise<void> {
  const params = new URLSearchParams({page: String(next), page_size: String(pageSize), q: filters.q.trim()})
  if (filters.banned) params.set('banned', filters.banned)
  if (filters.verified) params.set('verified', filters.verified)
  const result = await api<{items: Visitor[], page: number, total: number, group_id: number}>(base + '?' + params)
  if (result.group_id !== props.bot.group_id) {
    visitors.value = []
    total.value = 0
    opened.value = undefined
    throw new Error('转发群已变更，请刷新页面后重新查看')
  }
  if (!result.items.length && next > 1) return load(next - 1)
  visitors.value = result.items
  total.value = result.total
  page.value = result.page
}
function search(next = 1) {
  opened.value = undefined
  return run(() => load(next))
}
function moderation(visitor: Visitor, action: 'verify' | 'ban' | 'unban') {
  const verify = action === 'verify'
  const message = verify ? visitor.verified ? '已取消验证' : '访客已验证' : action === 'ban' ? '访客已封禁' : '访客已解封'
  return run(async () => {
    await api(base + '/' + visitor.user_id + '/' + action, 'POST', verify ? {verified: !visitor.verified} : undefined)
    opened.value = undefined
    await load()
  }, message)
}
async function open(visitor: Visitor) {
  await run(async () => {
    rules.value = await api<Rules>(base + '/' + visitor.user_id + '/permissions')
    note.value = visitor.note ?? ''
    opened.value = visitor
    await nextTick()
    panel.value?.scrollIntoView({block: 'start'})
  })
}
async function save(kind: 'note' | 'permissions') {
  const visitor = opened.value
  if (!visitor) return
  await run(async () => {
    if (kind === 'note') {
      const saved = await api<{note: string}>(base + '/' + visitor.user_id + '/note', 'PUT', {note: note.value})
      visitor.note = saved.note
      await load()
    } else {
      rules.value = await api<Rules>(base + '/' + visitor.user_id + '/permissions', 'PUT', rules.value)
    }
  }, kind === 'note' ? '访客备注已保存' : '访客权限已保存')
}
onMounted(() => search())
</script>

<template>
  <section class="panel">
    <div class="panel-heading"><div><h2>访客管理</h2><p>共 {{ total }} 位访客</p></div><Users :size="20" class="muted" /></div>
    <form class="filters mb" @submit.prevent="search()">
      <label class="field">搜索访客<input v-model="filters.q" type="search" placeholder="用户 ID、备注或 #标签" /></label>
      <label class="field">封禁状态
        <select v-model="filters.banned"><option value="">全部</option><option value="false">未封禁</option><option value="true">已封禁</option></select>
      </label>
      <label class="field">验证状态
        <select v-model="filters.verified"><option value="">全部</option><option value="true">已验证</option><option value="false">未验证</option></select>
      </label>
      <button class="btn" :disabled="busy">搜索</button>
    </form>
    <p v-if="error" class="notice error mb" role="alert">{{ error }}</p>
    <div v-if="opened && rules" ref="panel" class="editor mb">
      <div class="panel-heading"><h3>访客 {{ opened.user_id }}</h3>
        <button class="icon-btn" aria-label="关闭访客设置" :disabled="busy" @click="opened = undefined"><X :size="16" /></button>
      </div>
      <form @submit.prevent="save('note')">
        <label class="field">访客备注<textarea v-model="note" maxlength="2000" placeholder="留空可清除备注"></textarea></label>
        <button class="btn small mt" :disabled="busy || note === (opened.note ?? '')">保存备注</button>
      </form>
      <form class="mt" @submit.prevent="save('permissions')">
        <div class="rules">
          <label v-for="(name, key) in permissions" :key="key" class="field">{{ name }}
            <select v-model="rules[key]">
              <option value="inherit">使用全局设置</option><option value="allow">允许</option><option value="deny">禁止</option>
            </select>
          </label>
        </div>
        <button class="btn small mt" :disabled="busy">保存访客权限</button>
      </form>
    </div>
    <div v-for="visitor in visitors" :key="visitor.user_id" class="list-row">
      <div class="person">
        <div class="row gap-sm wrap">
          <strong class="mono">{{ visitor.user_id }}</strong>
          <span v-if="visitor.tag" class="badge">#{{ visitor.tag }}</span>
          <span v-if="visitor.banned" class="badge error">已封禁</span>
          <span v-if="visitor.verified" class="badge running">已验证</span>
        </div>
        <small>{{ visitor.message_count || 0 }} 条消息 · {{ visitor.note || '暂无备注' }}</small>
      </div>
      <div class="row gap-sm wrap">
        <button class="btn small" :disabled="busy" @click="open(visitor)">备注与权限</button>
        <button class="btn small" :disabled="busy" @click="moderation(visitor, 'verify')">{{ visitor.verified ? '取消验证' : '验证' }}</button>
        <button class="btn small danger" :disabled="busy" @click="moderation(visitor, visitor.banned ? 'unban' : 'ban')">{{ visitor.banned ? '解封' : '封禁' }}</button>
      </div>
    </div>
    <p v-if="!visitors.length && !error" class="empty">{{ busy ? '正在加载访客…' : '暂时没有符合条件的访客。' }}</p>
    <div v-if="total > pageSize" class="pagination">
      <button class="btn small" :disabled="busy || page === 1" @click="search(page - 1)">上一页</button>
      <span>{{ page }} / {{ Math.ceil(total / pageSize) }}</span>
      <button class="btn small" :disabled="busy || page * pageSize >= total" @click="search(page + 1)">下一页</button>
    </div>
  </section>
</template>

<style scoped>
.filters, .rules {display: grid; gap: 12px; align-items: end}
.filters {grid-template-columns: 2fr 1fr 1fr auto}
.rules {grid-template-columns: repeat(auto-fit, minmax(124px, 1fr))}
.editor {background: var(--soft); padding: 16px; border-radius: 8px; scroll-margin-top: 80px}
.person {min-width: 0; overflow-wrap: anywhere; flex: 1 1 220px}
.person small {display: block; margin-top: 5px; white-space: pre-wrap}
.person .badge {white-space: normal}
.list-row {flex-wrap: wrap}
@media(max-width: 680px) {
  .filters {grid-template-columns: repeat(2, minmax(0, 1fr))}
  .filters > :first-child, .filters > button {grid-column: 1/-1}
}
</style>
