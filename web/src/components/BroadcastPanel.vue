<script setup lang="ts">
import {computed, reactive, ref, watch} from 'vue'
import {Megaphone} from 'lucide-vue-next'
import {api} from '../api/client'
import {useFeedback} from '../composables/feedback'
import type {Bot, BroadcastTask} from '../types'
import StatusBadge from './StatusBadge.vue'

interface Delivery {
  text: string
  group_id: number
  tag_filter: string | null
  parse_mode: 'HTML' | 'Markdown' | null
}
const props = defineProps<{bot: Bot, disabled: boolean}>()
const emit = defineEmits<{failed: []}>()
const {busy, error, run} = useFeedback()
const form = reactive({text: '', scope: 'all', tag: '', mode: '' as '' | 'HTML' | 'Markdown'})
const preview = ref<{delivery: Delivery, total: number}>()
const task = defineModel<BroadcastTask>('task')
const base = computed(() => '/api/bots/' + props.bot.id)
const tag = computed(() => form.tag.trim().replace(/^#/, ''))
const ready = computed(() => props.bot.status === 'running' && (props.bot.group_id || props.bot.panel_only) && form.text.trim()
  && (form.scope === 'all' || /^[a-zA-Z0-9_-]{1,64}$/.test(tag.value)))
const locked = computed(() => busy.value || props.disabled)
const inProgress = computed(() => ['queued', 'running'].includes(task.value?.status ?? ''))

watch([() => props.bot.group_id, () => props.bot.status], () => {preview.value = undefined})

async function prepare() {
  const group = props.bot.group_id ?? 0
  if (!ready.value || locked.value) return
  await run(async () => {
    const delivery: Delivery = {
      text: form.text, group_id: group, tag_filter: form.scope === 'tag' ? tag.value : null, parse_mode: form.mode || null
    }
    const params = new URLSearchParams({banned: 'false', page_size: '1'})
    if (delivery.tag_filter) params.set('tag', delivery.tag_filter)
    const result = await api<{group_id: number, total: number}>(base.value + '/visitors?' + params)
    if ((result.group_id ?? 0) !== group || (props.bot.group_id ?? 0) !== group) throw new Error('转发群已变更，请刷新页面后重新确认')
    preview.value = {delivery, total: result.total}
  })
}

async function send() {
  const draft = preview.value
  if (!draft?.total || locked.value || !ready.value || inProgress.value) return
  await run(async () => {
    task.value = await api<BroadcastTask>(base.value + '/broadcast', 'POST', draft.delivery)
    preview.value = undefined
    form.text = ''
  }, '广播任务已提交')
}
async function refresh() {
  const id = task.value?.task_id
  if (!id) return
  await run(async () => {
    task.value = await api<BroadcastTask>(base.value + '/broadcast/' + id)
    if (task.value.status === 'error') emit('failed')
  })
}
</script>

<template>
  <section class="panel">
    <div class="panel-heading">
      <div><h2>广播</h2><p>单独选择广播范围。上方访客列表的筛选条件不影响收件人。</p></div>
      <Megaphone :size="20" class="muted" />
    </div>
    <form v-if="!preview" @submit.prevent="prepare">
      <fieldset class="form-grid" :disabled="locked">
        <label class="field">收件范围
          <select v-model="form.scope">
            <option value="all">所有未封禁访客</option>
            <option value="tag">指定标签的未封禁访客</option>
          </select>
        </label>
        <label v-if="form.scope === 'tag'" class="field">收件标签
          <input v-model="form.tag" placeholder="例如 support" required maxlength="65" />
          <small>按完整标签匹配，区分大小写。</small>
          <span v-if="form.tag && !/^[a-zA-Z0-9_-]{1,64}$/.test(tag)" class="error-text">使用 1 到 64 个字母、数字、下划线或短横线。</span>
        </label>
        <label class="field">消息格式
          <select v-model="form.mode"><option value="">纯文本</option><option>HTML</option><option>Markdown</option></select>
        </label>
        <label class="field full">广播内容
          <textarea v-model="form.text" required maxlength="4096" placeholder="广播内容"></textarea>
        </label>
      </fieldset>
      <div class="form-actions">
        <button class="btn primary" :disabled="!ready || locked || inProgress">预览广播</button>
      </div>
    </form>
    <div v-else>
      <div class="notice">
        <strong>预计发送给 {{ preview.total }} 位访客</strong><br />
        {{ bot.group_title || '仅面板收件' }}（{{ preview.delivery.group_id }}） ·
        {{ preview.delivery.tag_filter ? '标签 #' + preview.delivery.tag_filter : '全部未封禁访客' }} ·
        {{ preview.delivery.parse_mode || '纯文本' }}
      </div>
      <p class="draft">{{ preview.delivery.text }}</p>
      <small>发送时会重新检查标签和封禁状态，实际人数以任务结果为准。</small>
      <div class="form-actions">
        <button class="btn" :disabled="locked" @click="preview = undefined">返回编辑</button>
        <button class="btn primary" :disabled="locked || !ready || !preview.total || inProgress" @click="send">确认广播</button>
      </div>
    </div>
    <p v-if="error" class="error-text mt" role="alert">{{ error }}</p>
    <div v-if="task" class="notice mt">
      <StatusBadge :status="task.status" /> 已发送 {{ task.sent }} / {{ task.total }} · 失败 {{ task.failed }} · 跳过 {{ task.skipped }}
      <button class="btn link" :disabled="locked" @click="refresh">刷新进度</button>
    </div>
  </section>
</template>

<style scoped>
.draft {white-space: pre-wrap; overflow-wrap: anywhere; margin: 16px 0}
fieldset {min-width: 0}
</style>
