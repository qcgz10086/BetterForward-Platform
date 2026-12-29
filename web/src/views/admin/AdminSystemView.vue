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
const versionMessages = {
  current: '已是最新版本',
  update: '发现新版本',
  docs: '仅文档更新，无需升级',
  ahead: '当前部署领先于 GitHub 返回的提交，无需升级',
  different: '版本不同，请查看提交记录',
  unmarked: '当前构建未标注提交号',
  unavailable: '暂时无法获取更新信息，请稍后重试',
}
interface VersionInfo {
  current: string
  branch: string
  latest: string
  same: boolean | null
  deployed?: string
  apiIssue?: string
  status?: keyof typeof versionMessages
}
const version = ref<VersionInfo>()
function versionMessage(info: VersionInfo) {
  const status = info.status ?? (info.same === null ? 'unmarked' : info.same ? 'current' : 'different')
  return versionMessages[status]
}
function checkVersion() {
  version.value = undefined
  return run(async () => { version.value = await api('/api/admin/version') })
}
const ready = ref(false)
const cloudflare = import.meta.env.VITE_CLOUDFLARE
const master = ref('')
function connectMaster() {
  return run(async () => { master.value = (await api('/api/admin/master','POST')).username })
}
function restorePlatform(event: Event) {
  const data = new FormData(event.currentTarget as HTMLFormElement)
  return run(async () => {
    await api('/api/admin/restore-platform','POST',data)
    localStorage.removeItem('bf-token')
    location.replace('/login')
  })
}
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
    <template v-if="cloudflare">待发送广播 {{ overview.queue.main_queue_size }} 条 · 正在处理 {{ overview.queue.processing_users_count }} 个任务</template>
    <template v-else>等待处理 {{ overview.queue.main_queue_size }} 条 · 处理中 {{ overview.queue.processing_users_count }} 个会话 · 共享线程 {{ overview.queue.workers_count }} 个</template>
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
    <div class="panel-heading"><div><h2>面板版本</h2><p>与 GitHub 对应分支的最新提交比较，检查时不会更新服务。</p></div>
      <button class="btn" :disabled="busy" @click="checkVersion">检查版本</button></div>
    <p v-if="version" class="notice" role="status">
      <strong>{{ versionMessage(version) }}</strong> · 当前 {{ version.current }}
      <code v-if="version.deployed">{{ version.deployed.slice(0,12) }}</code>
      <template v-if="version.latest"> · GitHub {{ version.branch }}
        <a class="btn link" :href="'https://github.com/qcgz10086/BetterForward-Platform/commit/' + version.latest" target="_blank" rel="noopener noreferrer">{{ version.latest.slice(0,12) }}</a>
        <span v-if="version.apiIssue">{{ version.apiIssue === 'rate_limit' ? '（GitHub API 限流，已通过提交订阅核对）' : '（已通过提交订阅核对）' }}</span>
        <a v-if="version.deployed && version.deployed !== version.latest" class="btn link"
          :href="'https://github.com/qcgz10086/BetterForward-Platform/compare/' + version.deployed + '...' + version.latest"
          target="_blank" rel="noopener noreferrer">查看差异</a>
      </template>
      <span v-else-if="version.apiIssue === 'rate_limit'"> · GitHub API 已限流</span>
    </p>
  </section>
  <BackupPanel class="mt" />
  <section v-if="cloudflare" class="panel mt">
    <div class="panel-heading">
      <div><h2>母机器人</h2><p>在 Worker 设置 MASTER_BOT_TOKEN 后，注册当前域名的 Webhook 和 Mini App 菜单。</p></div>
      <button class="btn" :disabled="busy" @click="connectMaster">连接母机器人</button>
    </div>
    <p v-if="master">已连接 @{{ master }}</p>
    <details class="mt">
      <summary>恢复 Cloudflare 版整站备份</summary>
      <p class="notice mt">仅限没有机器人、邀请码或其他用户的站点。恢复会替换初始管理员资料，并接管启用中的机器人。</p>
      <form class="form-grid mt" @submit.prevent="restorePlatform">
        <label class="field">整站备份<input type="file" name="backup" accept=".bfb" required /></label>
        <label class="field">备份密码<input type="password" name="password" minlength="10" required /></label>
        <button class="btn danger" :disabled="busy">恢复整站并接管</button>
      </form>
    </details>
    <p v-if="error" class="error-text">{{ error }}</p>
  </section>
  <LegacyImport restore @imported="load" />
  <LegacyImport @imported="load" />
</template>
