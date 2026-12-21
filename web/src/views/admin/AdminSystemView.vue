<script setup lang="ts">
import {onMounted, reactive, ref} from 'vue'
import {Save, Server, Activity, RefreshCw} from 'lucide-vue-next'
import {api} from '../../api/client'
import {useFeedback} from '../../composables/feedback'
import LegacyImport from '../../components/LegacyImport.vue'
import BackupPanel from '../../components/BackupPanel.vue'

interface Overview {
  users: number
  bots: number
  running_bots: number
  error_bots: number
  queue: {main_queue_size: number, processing_users_count: number, workers_count: number}
}
const form = reactive({registration_mode: 'invite_only', default_max_bots: 3})
const overview = ref<Overview>()
const version = ref<{current: string, branch: string, latest: string, same: boolean | null}>()
function checkVersion() {
  return run(async () => { version.value = await api('/api/admin/version') })
}
const ready = ref(false)
const {busy, error, run} = useFeedback()
async function refresh() {
  overview.value = await api<Overview>('/api/admin/overview')
}
function load() {
  return run(async () => {
    if (!ready.value) {
      Object.assign(form, await api('/api/admin/settings'))
      ready.value = true
    }
    await refresh()
  })
}
async function save() {
  await run(() => api('/api/admin/settings', 'PUT', form), '系统设置已保存')
}
onMounted(load)
</script>

<template>
  <div class="page-heading">
    <div><div class="eyebrow">PLATFORM SETTINGS</div><h1>系统设置</h1><p>控制注册策略，查看平台运行状态。</p></div>
    <button class="btn" :disabled="busy" @click="load"><RefreshCw :size="15" />刷新状态</button>
  </div>
  <p v-if="error" class="notice error mb" role="alert">{{ error }}</p>
  <div class="metric-grid">
    <div class="metric"><Server class="metric-icon" :size="18" /><span>用户总数</span><strong>{{ overview?.users ?? '—' }}</strong></div>
    <div class="metric"><Activity class="metric-icon" :size="18" /><span>运行中机器人</span><strong>{{ overview?.running_bots ?? '—' }}</strong></div>
    <div class="metric"><span>机器人总数</span><strong>{{ overview?.bots ?? '—' }}</strong></div>
    <div class="metric"><span>异常机器人</span><strong>{{ overview?.error_bots ?? '—' }}</strong></div>
  </div>
  <p v-if="overview" class="notice mb">
    等待处理 {{ overview.queue.main_queue_size }} 条 · 处理中 {{ overview.queue.processing_users_count }} 个会话 · 共享线程 {{ overview.queue.workers_count }} 个
  </p>
  <form class="panel" @submit.prevent="save">
    <div class="panel-heading">
      <div><h2>准入策略</h2><p>调整后立即对新注册请求生效。</p></div>
      <button class="btn primary" :disabled="busy || !ready"><Save :size="15" />保存</button>
    </div>
    <div class="form-grid">
      <label class="field">注册模式
        <select v-model="form.registration_mode" :disabled="!ready">
          <option value="invite_only">仅邀请码</option><option value="open">开放注册</option><option value="closed">关闭注册</option>
        </select>
      </label>
      <label class="field">普通用户最大机器人数量
        <input v-model.number="form.default_max_bots" type="number" required min="1" max="100" :disabled="!ready" />
      </label>
    </div>
  </form>
  <section class="panel mt">
    <div class="panel-heading"><div><h2>面板版本</h2><p>与 GitHub 的 beta 分支比较，检查时不会更新服务。</p></div>
      <button class="btn" :disabled="busy" @click="checkVersion">检查版本</button></div>
    <p v-if="version" class="notice">当前 {{ version.current }} · {{ version.branch }}
      <a class="btn link" :href="'https://github.com/qcgz10086/BetterForward-Platform/commit/' + version.latest" target="_blank" rel="noopener noreferrer">{{ version.latest.slice(0,12) }}</a>
      {{ version.same === null ? '当前构建未标注提交号' : version.same ? '已是最新版本' : '版本不同，请查看提交记录' }}</p>
  </section>
  <BackupPanel class="mt" />
  <LegacyImport restore @imported="load" />
  <LegacyImport @imported="load" />
</template>
