<script setup lang="ts">
import {computed, ref, shallowRef} from 'vue'
import {Download, ExternalLink, Share2} from 'lucide-vue-next'
import {downloadBackup} from '../api/client'
import {useFeedback} from '../composables/feedback'
import {isTMA, webApp} from '../env/tma'
import type {Bot} from '../types'

const props = defineProps<{bot?: Bot}>()
const cloudflare = import.meta.env.VITE_CLOUDFLARE
const {busy, error, run} = useFeedback()
const password = ref('')
const confirmation = ref('')
const ready = shallowRef<File>()
const canShare = computed(() => ready.value && navigator.canShare?.({files: [ready.value]}))
const mismatch = computed(() => confirmation.value && confirmation.value !== password.value)
const valid = computed(() => password.value.length >= 10 && password.value.trim() && password.value === confirmation.value)
function saveFile(file: File) {
  const href = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = href
  link.download = file.name
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(href), 60000)
}
function generate() {
  if (!valid.value) return
  ready.value = undefined
  return run(async () => {
    const path = props.bot ? '/api/bots/' + props.bot.id + '/backup' : '/api/admin/backup'
    const file = await downloadBackup(path, password.value)
    password.value = confirmation.value = ''
    ready.value = file
    if (!isTMA.value) saveFile(file)
  })
}
async function share() {
  if (!ready.value) return
  try {await navigator.share({files: [ready.value]})}
  catch (e) {if ((e as Error).name !== 'AbortError') error.value = '此设备无法分享该文件，请改用浏览器下载。'}
}
function openBrowser() {
  const path = props.bot ? '/bots/' + props.bot.id + '?tab=general' : '/admin/system'
  webApp()?.openLink(location.origin + path)
}
</script>

<template>
  <section class="panel backup">
    <div class="panel-heading"><div>
      <h2>{{ bot ? '机器人备份与迁移' : '整站备份与迁移' }}</h2>
      <p v-if="bot">备份 @{{ bot.tg_bot_username }} 的配置、验证题库、访客、收件箱聊天原文与拦截记录、话题与消息映射、回复规则和垃圾词。恢复时需另填该机器人的有效 Token。</p>
      <p v-else-if="cloudflare">备份账号、系统设置、邀请码及所有机器人的数据和加密 Token。请另外保管 TOKEN_KEY。</p>
      <p v-else>备份平台账号、系统设置、邀请码以及全部机器人的数据和加密 Token。请另行保管原服务器的 .env，恢复时必须使用原主密钥。</p>
    </div></div>
    <details class="steps mb">
      <summary>{{ bot ? '如何在新平台恢复这个机器人？' : '如何在新站点恢复整站？' }}</summary>
      <ol v-if="bot">
        <li>选择消息较少的时段，在旧平台暂停机器人，再下载最后一份备份。暂停期间不转发新消息，使用群内转发时请保留原话题群和机器人权限。</li>
        <li>在新平台请管理员打开「系统设置 → 恢复机器人备份」，选择归属用户，上传 .bfb，输入备份密码和原 Bot Token。</li>
        <li>点击「恢复并接管」后检查运行状态并测试双向收发。旧平台保持暂停，再次启动会把消息切回旧平台。</li>
      </ol>
      <ol v-else-if="cloudflare">
        <li>在空白 Cloudflare 站点设置原 TOKEN_KEY，按需配置母机器人。</li>
        <li>在系统设置中恢复 Cloudflare 版整站备份，再登录并核对各个机器人。</li>
      </ol>
      <ol v-else>
        <li>迁移期间暂停写入，保存最后一份备份和原 .env，停止旧服务。</li>
        <li>在新服务器配置原 MASTER_ENCRYPTION_KEY 和母机器人 Token，更新访问域名。将备份命名为 platform.bfb，在项目环境执行以下命令，按提示输入密码：
          <code class="command">python -m platform_app.backup platform.bfb restored-data</code>
        </li>
        <li>将 restored-data 设为新平台的数据目录，再启动服务，检查机器人和 Webhook 状态。</li>
      </ol>
    </details>
    <form @submit.prevent="generate">
      <div class="form-grid">
        <label class="field">备份密码
          <input v-model="password" type="password" minlength="10" maxlength="256" placeholder="至少 10 个字符" autocomplete="new-password" required :disabled="busy" />
        </label>
        <label class="field">确认备份密码
          <input v-model="confirmation" type="password" minlength="10" maxlength="256" placeholder="再次输入密码" autocomplete="new-password" required :disabled="busy" />
          <small v-if="mismatch" class="error-text" role="alert">两次输入的密码不一致。</small>
        </label>
      </div>
      <div class="form-actions">
        <small>备份文件使用密码加密。请单独保存密码，遗失后无法恢复。</small>
        <button class="btn primary" :disabled="busy || !valid"><Download :size="16" />{{ busy ? '正在生成备份…' : isTMA ? '生成加密备份' : '下载加密备份' }}</button>
      </div>
    </form>
    <p v-if="error" class="notice error mt" role="alert">{{ error }}</p>
    <div v-if="ready" class="notice mt row wrap" role="status">
      <span>已生成 {{ ready.name }}</span>
      <button class="btn small" @click="saveFile(ready)">{{ isTMA ? '保存文件' : '重新下载' }}</button>
      <button v-if="canShare" class="btn small" @click="share"><Share2 :size="14" />分享或存入文件</button>
    </div>
    <p v-if="isTMA" class="muted mt">若 Telegram 无法保存，请在浏览器登录后下载。
      <button class="btn link" @click="openBrowser">在浏览器打开<ExternalLink :size="14" /></button>
    </p>
  </section>
</template>

<style scoped>
.backup {min-width: 0; overflow-wrap: anywhere}
.steps, .muted {font-size: 12px; line-height: 1.8}
summary {cursor: pointer; color: var(--accent); font-weight: 600}
ol {padding-left: 20px; margin: 10px 0}
li + li {margin-top: 6px}
.command {display: block; margin-top: 6px; background: var(--soft); padding: 8px; border-radius: 6px}
.form-actions {align-items: center; justify-content: space-between; flex-wrap: wrap}
.form-actions small {line-height: 1.6}
@media(max-width: 700px) {.form-actions .btn {width: 100%}}
</style>
