<script setup lang="ts">
import {computed, nextTick, onMounted, reactive, ref} from 'vue'
import {api} from '../api/client'
import {useFeedback} from '../composables/feedback'

type Reply = {
  id: number
  key?: string
  value?: string
  type?: string
  is_regex?: boolean | number
  start_time?: string | null
  end_time?: string | null
  content?: string
}

const props = defineProps<{botId: number, automatic: boolean}>()
const {busy, error, run} = useFeedback()
const items = ref<Reply[]>([])
const editId = ref<number>()
const removing = ref<number>()
const editor = ref<HTMLFormElement>()
const form = reactive({key: '', value: '', is_regex: false, type: 'text', start_time: '', end_time: ''})
const path = computed(() => '/api/bots/' + props.botId + (props.automatic ? '/auto-responses' : '/templates'))
const types = {text: '文本', photo: '图片', video: '视频', document: '文档', sticker: '贴纸'}
const name = computed(() => props.automatic ? '回复' : '模板')
async function load() {
  items.value = await api<Reply[]>(path.value)
}

async function edit(item?: Reply) {
  editId.value = item?.id
  removing.value = undefined
  Object.assign(form, {
    key: item?.key ?? '', value: item?.value ?? item?.content ?? '', type: item?.type ?? 'text',
    is_regex: Boolean(item?.is_regex), start_time: item?.start_time ?? '', end_time: item?.end_time ?? ''
  })
  if (item) {
    await nextTick()
    editor.value?.scrollIntoView({block: 'start'})
  }
}
async function save() {
  const id = editId.value
  await run(async () => {
    const data = props.automatic ? {...form} : {content: form.value}
    await api(path.value + (id == null ? '' : '/' + id), id == null ? 'POST' : 'PUT', data)
    await edit()
    await load()
  }, name.value + (id == null ? '已添加' : '已保存'))
}
async function remove(id: number) {
  await run(async () => {
    await api(path.value + '/' + id, 'DELETE')
    if (editId.value === id) await edit()
    removing.value = undefined
    items.value = items.value.filter(i => i.id !== id)
  }, name.value + '已删除')
}
onMounted(() => run(load))
</script>

<template>
  <section class="panel">
    <div class="panel-heading">
      <div>
        <h2>{{ automatic ? '自动回复' : '快捷模板' }}</h2>
        <p v-if="automatic">按机器人时区匹配时段，留空则全天生效。结束时间可跨到次日。</p>
        <p v-else>在访客话题中发送 /r 和序号即可使用模板。删除后，后续模板的序号会依次前移。</p>
      </div>
    </div>
    <form ref="editor" class="form-grid mb" @submit.prevent="save">
      <template v-if="automatic">
        <label class="field">触发词<input v-model="form.key" required maxlength="1000" placeholder="例如，您好" /></label>
        <label class="field">回复类型
          <select v-model="form.type">
            <option v-for="(label, value) in types" :key="value" :value="value">{{ label }}</option>
          </select>
        </label>
        <label class="field">开始时间<input v-model="form.start_time" type="time" :required="!!form.end_time" /></label>
        <label class="field">结束时间<input v-model="form.end_time" type="time" :required="!!form.start_time" /></label>
        <label class="check-field full"><input v-model="form.is_regex" type="checkbox" /> 用正则表达式匹配</label>
      </template>
      <label class="field full">{{ automatic ? '回复内容' : '模板内容' }}
        <textarea v-model="form.value" required maxlength="4096"
                  :placeholder="automatic ? form.type === 'text' ? '填写回复文本' : '填写 Telegram 文件 ID' : '输入模板内容'"></textarea>
      </label>
      <p v-if="error" class="error-text full" role="alert">{{ error }}</p>
      <div class="row full">
        <button class="btn primary" :disabled="busy || !form.value.trim() || (automatic && !form.key.trim())">
          {{ (editId == null ? '添加' : '保存') + name }}
        </button>
        <button v-if="editId != null" type="button" class="btn" :disabled="busy" @click="edit()">取消编辑</button>
      </div>
    </form>
    <div v-for="(item, index) in items" :key="item.id" class="list-row">
      <div class="content">
        <h3>{{ automatic ? item.key : '/r ' + (index + 1) }}</h3>
        <small v-if="automatic">{{ item.is_regex ? '正则匹配' : '完全匹配' }} ·
          {{ item.start_time && item.end_time ? item.start_time + ' – ' + item.end_time : '全天' }}
        </small>
        <p>{{ automatic ? item.value : item.content }}</p>
      </div>
      <div v-if="removing === item.id" class="row gap-sm">
        <button class="btn small" :disabled="busy" @click="removing = undefined">取消</button>
        <button class="btn small danger" :disabled="busy" @click="remove(item.id)">确认删除</button>
      </div>
      <div v-else class="row gap-sm">
        <button class="btn small" :disabled="busy" @click="edit(item)">编辑</button>
        <button class="btn small danger" :disabled="busy" @click="removing = item.id">删除</button>
      </div>
    </div>
    <div v-if="!items.length && !busy" class="empty"><p>暂无{{ automatic ? '自动回复' : '快捷模板' }}。</p></div>
  </section>
</template>

<style scoped>
form {scroll-margin-top: 80px}
.list-row {flex-wrap: wrap}
.content {min-width: 0; overflow-wrap: anywhere; flex: 1 1 220px}
.content p {white-space: pre-wrap; margin-top: 6px}
input[type=time] {min-width: 0}
</style>
