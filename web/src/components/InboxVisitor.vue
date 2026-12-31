<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { X } from 'lucide-vue-next'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'

const props = defineProps<{
  botId: number
  person: {
    uid: number
    note?: string
    nickname?: string
    name: string
    username?: string
    bio?: string
    banned?: boolean
  }
}>()
const emit = defineEmits<{ close: []; refresh: [banned?: boolean] }>()
const path = '/api/bots/' + props.botId + '/visitors/' + props.person.uid
const { busy, error, run } = useFeedback()
const note = ref(props.person.note || '')
const labels = {
  photo: '图片',
  sticker: '贴纸',
  video: '视频',
  voice: '语音',
  file: '文件',
  link: '链接',
  username: '用户名',
}
const permissions = ref<Record<string, string>>()
const verified = ref<boolean>()
onMounted(() =>
  run(async () => {
    permissions.value = await api(path + '/permissions')
    const data = await api('/api/bots/' + props.botId + '/visitors?q=' + props.person.uid)
    const user = data.items.find((v: { user_id: number }) => v.user_id === props.person.uid)
    if (user) verified.value = !!user.verified
  }),
)
function update(action: string) {
  run(async () => {
    if (action === 'note') note.value = (await api(path + '/note', 'PUT', { note: note.value })).note || ''
    else if (action === 'permissions')
      permissions.value = await api(path + '/permissions', 'PUT', permissions.value)
    else if (action === 'verify') {
      await api(path + '/verify', 'POST', { verified: !verified.value })
      verified.value = !verified.value
    } else await api(path + '/' + action, 'POST')
    emit('refresh', action === 'ban' ? true : action === 'unban' ? false : undefined)
  }, '访客资料已更新')
}
</script>
<template>
  <section
    class="visitor-card animate-drawer-right p-4 space-y-4 bg-slate-50/50 dark:bg-slate-900/40 text-xs overflow-auto custom-scroll wrap-anywhere"
  >
    <div class="row between">
      <h2>访客资料</h2>
      <button class="icon-btn" aria-label="关闭访客资料" @click="emit('close')"><X :size="16" /></button>
    </div>
    <div class="text-center space-y-1">
      <div class="size-12 rounded-2xl bg-tg-600 text-white grid place-items-center mx-auto mb-2 text-lg font-bold">
        {{ Array.from(person.nickname || person.name || String(person.uid))[0] }}
      </div>
      <strong>{{ person.nickname || person.name }}</strong>
      <p class="muted">{{ person.username ? '@' + person.username + ' · ' : '' }}{{ person.uid }}</p>
      <p>{{ person.bio }}</p>
    </div>
    <p v-if="error" class="notice error">{{ error }}</p>
    <fieldset class="space-y-3" :disabled="busy">
      <label class="field">访客备注<input v-model="note" placeholder="添加备注" /></label>
      <button class="btn small w-full" @click="update('note')">保存备注</button>
      <div class="flex gap-2 flex-wrap">
        <button v-if="verified !== undefined" class="btn small flex-1" @click="update('verify')">
          {{ verified ? '取消验证' : '通过验证' }}
        </button>
        <button class="btn small danger flex-1" @click="update(person.banned ? 'unban' : 'ban')">
          {{ person.banned ? '解除封禁' : '封禁访客' }}
        </button>
      </div>
    </fieldset>
    <fieldset v-if="permissions" class="space-y-2" :disabled="busy">
      <h3 class="text-xs">单用户内容权限</h3>
      <label v-for="(label, key) in labels" :key="key" class="row between"
        >{{ label }}
        <select v-model="permissions[key]" class="rounded-lg p-1 bg-slate-100 dark:bg-slate-800">
          <option value="inherit">继承默认</option>
          <option value="allow">允许</option>
          <option value="deny">禁止</option>
        </select>
      </label>
      <button class="btn primary w-full" @click="update('permissions')">保存权限</button>
    </fieldset>
  </section>
</template>
