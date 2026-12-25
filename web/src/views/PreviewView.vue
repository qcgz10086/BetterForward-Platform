<script setup lang="ts">
import { ref, watch } from 'vue'
import { useWorkspace, workspaceUrl } from '../stores/workspace'
import { api } from '../api/client'
import VisitorFields from '../components/VisitorFields.vue'
import PublicCard from '../components/PublicCard.vue'
const work = useWorkspace()
const profile = ref(false)
const personal = ref({ nickname: '', bio: '', color: 'blue' })
const page = ref<{
  title: string
  presence: string
  color: string
  introduction: string
  hours: string
  button: string
  published: boolean
}>()
const error = ref('')
watch(
  () => work.active?.id,
  async (id, _, onCleanup) => {
    page.value = undefined
    error.value = ''
    if (!id) return
    let stale = false
    onCleanup(() => {
      stale = true
    })
    try {
      const data = await api('/api/bots/' + id + '/inbox/settings')
      if (!stale) page.value = data
    } catch (e) {
      if (!stale) error.value = (e as Error).message
    }
  },
  { immediate: true },
)
</script>
<template>
  <div class="max-w-3xl mx-auto space-y-5">
    <div v-if="work.active" class="panel row wrap between">
      <select
        :value="work.active.id"
        class="bot-picker"
        aria-label="切换机器人"
        @change="work.current = Number(($event.target as HTMLSelectElement).value)"
      >
        <option v-for="b in work.bots" :key="b.id" :value="b.id">
          {{ b.tg_bot_name }} (@{{ b.tg_bot_username }})
        </option>
      </select>
      <RouterLink
        class="btn"
        :to="workspaceUrl(work.active) + (work.active.group_id || work.active.panel_only ? '?tab=desk' : '')"
        >接待与主页</RouterLink
      >
    </div>
    <p v-if="work.error || error" class="notice error">{{ work.error || error }}</p>
    <template v-else-if="work.active && page">
      <div class="tabs w-fit mx-auto p-1 bg-white dark:bg-slate-900 rounded-xl">
        <button :class="{ active: !profile }" @click="profile = false">机器人公开主页</button>
        <button :class="{ active: profile }" @click="profile = true">访客 /profile 编辑页</button>
      </div>
      <div v-if="profile" class="panel stack max-w-md mx-auto animate-panel">
        <p class="text-xs rounded-lg px-3 py-2 bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-300">
          预览模式 · 实际访客通过 /profile 获取 5 分钟有效的一次性链接
        </p>
        <div :class="'profile-sample ' + personal.color">{{ Array.from(personal.nickname)[0] || '我' }}</div>
        <h2 class="text-center">{{ personal.nickname || '我的个人主页' }}</h2>
        <p class="text-center muted">{{ personal.bio }}</p>
        <VisitorFields v-model="personal" />
        <p class="muted text-xs">此处的编辑仅用于预览，不会写入访客资料。</p>
      </div>
      <div v-else class="max-w-md mx-auto animate-panel space-y-4" :key="work.active.id">
        <PublicCard :page="page" :name="work.active.tg_bot_name" :username="work.active.tg_bot_username" />
        <a
          v-if="page.published && work.active.status === 'running'"
          class="btn link"
          target="_blank"
          rel="noopener"
          :href="'/p/' + work.active.bot_uid"
          >打开公开主页 ↗</a
        >
        <p v-else class="muted text-xs">仅你可见。开启公开主页并启动机器人后，访客即可访问。</p>
        <p class="notice">访客向机器人发送 /profile 可设置仅接待人员可见的昵称和介绍。</p>
      </div>
    </template>
    <RouterLink v-else-if="!work.busy && !work.active" class="btn primary" to="/bots/new"
      >接入你的第一个机器人</RouterLink
    >
  </div>
</template>

<style scoped>
.profile-sample {
  margin: auto;
  width: 56px;
  text-align: center;
  line-height: 56px;
  background: #0088cc;
  color: white;
  border-radius: 16px;
  font-size: 20px;
  font-weight: 700;
}
.teal {
  background: #0f766e;
}
.violet {
  background: #7c3aed;
}
.rose {
  background: #e11d48;
}
</style>
