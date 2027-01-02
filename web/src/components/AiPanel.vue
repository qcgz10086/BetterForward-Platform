<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Sparkles, Zap, Languages, ShieldCheck, Save } from 'lucide-vue-next'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'
import LocalFilterPanel from './LocalFilterPanel.vue'

interface AiSettings {
  base_url: string
  model: string
  moderation: boolean
  threshold: number
  translation: boolean
  admin_language: string
  visitor_language: string
}
interface Snapshot {
  config: AiSettings
  urls: string[]
  has_key: boolean
  revision: number
  warning: string | null
}
const props = defineProps<{ botId: number }>()
const path = '/api/bots/' + props.botId + '/ai'
const { busy, error, run } = useFeedback()
const saved = ref<Snapshot>()
const form = ref<AiSettings>()
const key = ref('')
const clearKey = ref(false)
const sameService = computed(() => saved.value?.config.base_url === form.value?.base_url)
const canReuse = computed(
  () => saved.value?.has_key && !saved.value.warning && sameService.value && !clearKey.value,
)
const languages = {
  zh: '简体中文',
  'zh-TW': '繁體中文',
  en: '英语',
  ja: '日语',
  ko: '韩语',
  ru: '俄语',
  fr: '法语',
  de: '德语',
  es: '西班牙语',
  pt: '葡萄牙语',
  it: '意大利语',
  ar: '阿拉伯语',
  tr: '土耳其语',
  th: '泰语',
  vi: '越南语',
  id: '印度尼西亚语',
  hi: '印地语',
  uk: '乌克兰语',
}
const models: Record<string, string> = {
  'https://api.openai.com/v1': 'gpt-4o-mini',
  'https://api.deepseek.com/v1': 'deepseek-chat',
  'https://openrouter.ai/api/v1': 'openai/gpt-4o-mini',
}
function apply(snapshot: Snapshot) {
  saved.value = snapshot
  form.value = { ...snapshot.config }
  key.value = ''
  clearKey.value = false
}
function load() {
  return run(async () => apply(await api<Snapshot>(path)))
}
const presets = ['OpenAI', 'DeepSeek', 'OpenRouter']
function editAddress(value: string) {
  if (!form.value || value === form.value.base_url) return
  form.value.base_url = value
  key.value = ''
  clearKey.value = false
}
function usePreset(url: string) {
  if (!form.value || !saved.value) return
  editAddress(url)
  form.value.model = sameService.value ? saved.value.config.model : models[url] || ''
}
function submit(test: boolean) {
  return run(
    async () => {
      if (!form.value || !saved.value) return
      const address = form.value.base_url.trim().replace(/\/+$/, '').replace(/\/chat\/completions$/, '')
      if (!address.startsWith('https://')) throw new Error('请填写 HTTPS 服务根地址')
      form.value.base_url = address
      if ((test || form.value.moderation || form.value.translation) && !canReuse.value && !key.value.trim()) {
        throw new Error('请填写当前服务的 API 密钥')
      }
      const body = {
        config: form.value,
        revision: saved.value.revision,
        api_key: key.value,
        clear_key: clearKey.value,
      }
      if (test) await api(path + '/test', 'POST', body)
      else apply(await api<Snapshot>(path, 'PUT', body))
    },
    test ? '连接成功，模型已返回有效结果。设置尚未保存。' : 'AI 设置已保存',
  )
}
onMounted(load)
</script>

<template>
  <LocalFilterPanel :bot-id="botId" class="mb-5" />
  <form class="stack" @submit.prevent="submit(false)">
    <div v-if="error" class="notice error row wrap" role="alert">
      {{ error }} <button type="button" class="btn small" :disabled="busy" @click="load">重新读取</button>
    </div>
    <fieldset v-if="form && saved" class="panel stack ai-fields" :disabled="busy">
      <div v-if="saved.warning" role="alert" class="notice error">
        {{ saved.warning }} AI 暂停期间，消息按本地规则处理。
      </div>
      <section>
        <div class="panel-heading">
          <div>
            <h2 class="row gap-sm"><Sparkles class="text-violet-500" :size="16" />AI 防广告评分与双向实时翻译</h2>
            <p>仅对当前机器人生效。请选择支持 Chat Completions 和 JSON 输出的模型。</p>
          </div>
          <button type="button" class="btn" :disabled="clearKey" @click="submit(true)">
            <Zap :size="14" class="text-violet-500" />测试连接
          </button>
        </div>
        <div class="form-grid">
          <div class="field full">
            <label for="ai-base-url">服务地址</label>
            <input id="ai-base-url" type="url" required maxlength="2048" spellcheck="false"
              placeholder="https://api.example.com/v1" :value="form.base_url"
              @input="editAddress(($event.target as HTMLInputElement).value)" />
            <div class="row wrap gap-sm">
              <span class="muted text-xs">快速填入</span>
              <button v-for="(url, index) in saved.urls" :key="url" type="button"
                class="btn small preset" :aria-pressed="form.base_url === url"
                :title="url" @click="usePreset(url)">{{ presets[index] || url }}</button>
            </div>
            <small>可直接输入兼容 OpenAI 的公网 HTTPS 根地址。系统会自动追加 /chat/completions。</small>
          </div>
          <label class="field"
            >模型名称
            <input v-model.trim="form.model" required maxlength="150" placeholder="填写服务商提供的模型 ID" />
          </label>
          <label class="field full"
            >API 密钥
            <input
              v-model="key"
              type="password"
              autocomplete="new-password"
              maxlength="1024"
              :disabled="clearKey"
              :placeholder="canReuse ? '已加密保存，留空沿用当前密钥' : '请输入当前服务的密钥'"
            />
            <small v-if="!sameService && saved.has_key">切换服务并保存后，原密钥将被移除。</small>
          </label>
          <label v-if="saved.has_key && sameService" class="check-field full">
            <input v-model="clearKey" type="checkbox" @change="key = ''" />保存时移除密钥，请先关闭两项功能
          </label>
        </div>
      </section>
      <div class="grid md:grid-cols-2 gap-4 miniapp-stack">
        <section class="service">
          <div class="panel-heading">
            <div>
              <h2 class="row"><ShieldCheck :size="18" />智能防广告</h2>
              <p>先按本地规则过滤。开启本地机器学习后，明确正常的纯文本会跳过 AI 审核，只有拿不准的消息才交给 AI 评分。翻译独立生效。拦截消息仅进入面板拦截箱。</p>
            </div>
            <label class="check-field"><input v-model="form.moderation" type="checkbox" />启用防广告</label>
          </div>
          <label v-if="form.moderation" class="field"
            >拦截阈值（1–100）
            <input v-model.number="form.threshold" type="number" required min="1" max="100" step="1" />
            <small>默认 90 分。调低阈值会拦截更多消息，也可能增加误判。</small>
          </label>
        </section>
        <section class="service">
          <div class="panel-heading">
            <div>
              <h2 class="row"><Languages :size="18" />双向翻译</h2>
              <p>在原文下方附上译文。相同语言、无法识别或服务异常时只转发原文。</p>
            </div>
            <label class="check-field"><input v-model="form.translation" type="checkbox" />启用翻译</label>
          </div>
          <div v-if="form.translation" class="form-grid">
            <label class="field"
              >访客消息译为
              <select v-model="form.admin_language">
                <option v-for="(name, code) in languages" :key="code" :value="code">{{ name }}</option>
              </select>
            </label>
            <label class="field"
              >管理员回复译为
              <select v-model="form.visitor_language">
                <option value="auto">自动跟随每位访客的语言</option>
                <option v-for="(name, code) in languages" :key="code" :value="code">{{ name }}</option>
              </select>
            </label>
          </div>
        </section>
      </div>
      <div class="notice">
        启用后，所选服务会收到需要处理的消息正文和媒体说明。测试连接只发送示例文本。服务商可能按用量收费。
      </div>
      <div class="row">
        <button class="btn primary" type="submit"><Save :size="15" />保存 AI 设置</button>
      </div>
    </fieldset>
    <div v-else-if="busy" class="loading">正在读取 AI 设置…</div>
  </form>
</template>

<style scoped>
.preset {
  max-width: 100%;
  height: auto;
  white-space: normal;
  overflow-wrap: anywhere;
}
.preset[aria-pressed='true'] {
  color: var(--accent);
  border-color: currentColor;
}

.ai-fields {
  min-width: 0;
  margin: 0;
}
.service {
  padding: 16px;
  border-radius: 12px;
  background: var(--bg);
  border: 1px solid var(--border);
}
.service .form-grid {
  grid-template-columns: 1fr;
}
.ai-fields .panel-heading {
  flex-wrap: wrap;
}
.ai-fields .panel-heading p {
  line-height: 1.7;
}
.ai-fields .check-field {
  flex-shrink: 0;
}
</style>
