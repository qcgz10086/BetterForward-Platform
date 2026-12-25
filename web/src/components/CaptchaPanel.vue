<script setup lang="ts">
import CaptchaPreview from './CaptchaPreview.vue'
import { computed, ref, toRaw, watch } from 'vue'
import {
  Calculator,
  MousePointerClick,
  Smile,
  MessagesSquare,
  Sticker,
  SlidersHorizontal,
  Cloud,
  Shield,
  Check,
  Save,
  Plus,
  Trash2,
} from 'lucide-vue-next'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'
import type { CaptchaSettings } from '../types'

const props = defineProps<{ botId: number; settings: CaptchaSettings; disabled: boolean }>()
type Changes = Partial<Omit<CaptchaSettings, 'tguard_ready'>>
const emit = defineEmits<{ save: [value: Changes & { expected: Changes }]; reload: [] }>()
const preview = ref(false)
const icons = [Calculator, MousePointerClick, Smile, MessagesSquare, Sticker, SlidersHorizontal, Cloud, Shield]
const methods = [
  { key: 'math', title: '数学题', hint: '自动生成 1 到 10 的加法题。访客看到「3 + 5 = ?」后回复 8 即可。' },
  { key: 'button', title: '点击按钮', hint: '访客点击消息下方的「点击验证」即可通过，无需输入文字。' },
  { key: 'emoji', title: '表情匹配', hint: '机器人随机指定一个表情，访客在 6 个按钮里点选相同的表情。' },
  { key: 'qa', title: '自定义问答', hint: '在下方添加 1 至 10 道题。每次随机抽一道，答中任一正确答案即可。' },
  { key: 'sticker', title: '贴纸验证', hint: '选择让访客发送任意贴纸，或要求访客发回机器人展示的指定贴纸。' },
  { key: 'slider', title: '自托管滑块', hint: '访客拖动拼块对齐缺口。本站生成和核验，每题最多尝试 3 次。' },
  {
    key: 'turnstile',
    title: 'Cloudflare Turnstile',
    hint: '由站长为当前域名配置 TURNSTILE_SITE_KEY 和 TURNSTILE_SECRET_KEY。',
  },
  {
    key: 'tguard',
    title: 'TGuard 网页验证',
    hint: '需要独立的 TGuard 服务。访客打开验证页完成操作，再返回对话确认。',
  },
] as const
const { busy, error, run } = useFeedback()
const config = ref<CaptchaSettings>(structuredClone(toRaw(props.settings)))
const originalSticker = ref(props.settings.sticker)
watch(
  () => props.settings,
  (settings) => {
    config.value = structuredClone(toRaw(settings))
    originalSticker.value = settings.sticker
    apiKey.value = apiUrl.value = error.value = ''
  },
)
const active = (name: string) => config.value.methods.includes(name)
const apiUrl = ref('')
const apiKey = ref('')
const problem = computed(() => {
  const { qa, sticker, tguard_ready } = config.value
  if (active('qa') && !qa.length) return '请添加至少一道题，或取消勾选自定义问答。'
  if (active('qa') && qa.some((q) => !q.question.trim() || !q.answers.some((answer) => answer.trim())))
    return '每道题都需要问题和至少一个正确答案。'
  if (active('sticker') && sticker.mode === 'match' && (!sticker.file_id || !sticker.file_unique_id))
    return '请填写指定贴纸的两个 ID，或选择任意贴纸。'
  if (active('tguard') && !tguard_ready) return '请先保存 TGuard 地址和密钥，再保存验证设置。'
  return ''
})
function reloadSticker() {
  return run(async () => {
    const { sticker } = await api<CaptchaSettings>('/api/bots/' + props.botId + '/captcha')
    if (!sticker.file_id || !sticker.file_unique_id) throw new Error('尚未设置目标贴纸，请先在话题群中发送贴纸。')
    originalSticker.value = sticker
    config.value.sticker = { ...sticker, mode: 'match' }
  }, '已读取目标贴纸')
}
function saveConnection() {
  return run(async () => {
    await api('/api/bots/' + props.botId + '/general', 'PUT', {
      tguard_api_url: apiUrl.value,
      tguard_api_key: apiKey.value,
      expected: { tguard_ready: false },
    })
    apiKey.value = ''
    config.value.tguard_ready = true
  }, 'TGuard 连接信息已保存')
}
function save() {
  if (problem.value || props.disabled || busy.value) return
  const { methods, sticker, captcha_verification_days, qa } = config.value
  const changes: Changes = {}
  const original = { ...props.settings, sticker: originalSticker.value }
  if (captcha_verification_days !== original.captcha_verification_days)
    changes.captcha_verification_days = captcha_verification_days
  if (JSON.stringify(methods) !== JSON.stringify(original.methods)) changes.methods = methods
  if (active('qa') && JSON.stringify(qa) !== JSON.stringify(original.qa)) changes.qa = qa
  if (active('sticker') && JSON.stringify(sticker) !== JSON.stringify(original.sticker)) changes.sticker = sticker
  const expected = Object.fromEntries(
    (Object.keys(changes) as (keyof Changes)[]).map((key) => [key, original[key]]),
  )
  emit('save', { ...changes, expected })
}
</script>

<template>
  <section class="panel captcha-panel">
    <div class="panel-heading">
      <div>
        <h2>人机验证策略（8 种方式随机抽取）</h2>
        <p>勾选后保存。多选时每次随机使用一种，全部取消并保存即可关闭。</p>
      </div>
      <button type="button" class="btn link" @click="preview = true">体验 H5 验证页（5 分钟限时）</button>
      <CaptchaPreview v-if="preview" @close="preview = false" />
      <span class="badge" :class="{ running: config.methods.length }">{{
        config.methods.length ? '已选 ' + config.methods.length + ' 种' : '未选择'
      }}</span>
    </div>
    <p class="hint">
      未验证的访客发送普通私信时会收到验证题，/start 只显示欢迎语。除 TGuard 外，每题限时 5
      分钟，超时后重新发消息即可。要重测，可在「访客与广播」为测试账号点「取消验证」。
    </p>
    <form id="verification-settings" @submit.prevent="save">
      <fieldset class="method-grid" :disabled="disabled || busy">
        <legend class="sr-only">验证方式</legend>
        <label
          v-for="(item, index) in methods"
          :key="item.key"
          class="method card-lift"
          :class="{ selected: active(item.key) }"
        >
          <span class="row between"
            ><component :is="icons[index]" :size="16" :class="active(item.key) ? 'text-tg-600' : 'muted'" />
            <input v-model="config.methods" type="checkbox" :value="item.key" :aria-label="item.title"
          /></span>
          <span
            ><strong>{{ item.title }}</strong
            ><small>{{ item.hint }}</small></span
          >
        </label>
      </fieldset>
      <fieldset v-if="active('qa')" class="section" :disabled="disabled">
        <legend>问答题库 · {{ config.qa.length }}/10</legend>
        <p class="hint">
          每行填写一个可接受的答案。忽略首尾空格和英文大小写。例如「一年有几个月？」可分别填 12 和 十二。
        </p>
        <div v-for="(item, index) in config.qa" :key="index" class="question">
          <label class="field"
            >问题 {{ index + 1 }}<input v-model="item.question" required placeholder="一年有几个月？"
          /></label>
          <label class="field"
            >正确答案 {{ index + 1 }}
            <textarea
              :value="item.answers.join('\n')"
              required
              placeholder="每行一个正确答案"
              @input="item.answers = ($event.target as HTMLTextAreaElement).value.split('\n')"
            ></textarea>
          </label>
          <button
            type="button"
            class="icon-btn"
            :aria-label="'移除问题 ' + (index + 1)"
            @click="config.qa.splice(index, 1)"
          >
            <Trash2 :size="16" />
          </button>
        </div>
        <button
          type="button"
          class="btn small"
          :disabled="config.qa.length >= 10"
          @click="config.qa.push({ question: '', answers: [] })"
        >
          <Plus :size="14" />添加问题
        </button>
      </fieldset>
      <fieldset v-if="active('sticker')" class="section" :disabled="disabled">
        <legend>贴纸验证模式</legend>
        <label class="field">
          <select v-model="config.sticker.mode" aria-label="贴纸验证模式">
            <option value="any">任意贴纸</option>
            <option value="match">匹配指定贴纸</option>
          </select>
          <small v-if="config.sticker.mode === 'any'"
            >访客发送一张 Telegram 贴纸即可，文字表情和图片不算贴纸。</small
          >
        </label>
        <template v-if="config.sticker.mode === 'match'">
          <p class="hint mt">
            在话题群的主聊天中发送 /help，依次选择「验证码设置 → 配置贴纸验证 →
            设置目标贴纸」，按提示发送贴纸。回到此处点击「读取目标贴纸」，再保存。也可以手动填入同一张贴纸的两个
            ID。
          </p>
          <button type="button" class="btn small mb" :disabled="busy" @click="reloadSticker">读取目标贴纸</button>
          <div class="form-grid">
            <label class="field"
              >贴纸 file_id<input v-model.trim="config.sticker.file_id" required /><small
                >本机器人发送示例贴纸时使用。</small
              ></label
            >
            <label class="field"
              >贴纸 file_unique_id<input v-model.trim="config.sticker.file_unique_id" required /><small
                >用于核对访客发回的贴纸。</small
              ></label
            >
          </div>
        </template>
      </fieldset>
    </form>
    <section v-if="active('tguard')" class="section">
      <h3>TGuard 连接</h3>
      <p class="hint">
        填写服务根地址（例如 https://guard.example.com）和 TGuard 提供的 API 密钥，地址无需追加
        /api。访客完成网页验证后，如未自动通过，可点击「确认验证」。
      </p>
      <p v-if="config.tguard_ready" class="row ready">
        <Check :size="15" />已填写地址和密钥。如需更换，请到「基础与欢迎语」修改。
      </p>
      <form v-else @submit.prevent="saveConnection">
        <div class="form-grid">
          <label class="field"
            >TGuard API 地址<input
              v-model.trim="apiUrl"
              type="url"
              required
              placeholder="https://guard.example.com"
          /></label>
          <label class="field"
            >TGuard API 密钥<input v-model.trim="apiKey" type="password" autocomplete="new-password" required
          /></label>
        </div>
        <button class="btn small mt" :disabled="busy || disabled || !apiKey || !apiUrl">保存 TGuard 连接</button>
      </form>
    </section>
    <div v-if="error" role="alert" class="notice error mt">
      {{ error }}
      <button type="button" class="btn small" :disabled="disabled || busy" @click="emit('reload')">
        重新读取设置
      </button>
    </div>
    <div class="section validity">
      <label class="field"
        >验证有效天数
        <input
          v-model.number="config.captcha_verification_days"
          form="verification-settings"
          type="number"
          required
          min="0"
          max="36500"
          step="1"
          :disabled="disabled"
        />
      </label>
      <p class="hint">
        填写 0 至 36500 的整数。0 表示永久有效，7 表示通过后 7
        天内免验证。过期后再发私信需要重新验证。修改天数也会影响已验证的访客。
      </p>
    </div>
    <div class="form-actions">
      <p v-if="problem" class="hint" role="status">{{ problem }}</p>
      <button class="btn primary" form="verification-settings" :disabled="disabled || busy || !!problem">
        <Save :size="15" />保存设置
      </button>
    </div>
  </section>
</template>

<style scoped>
.captcha-panel,
fieldset,
.method span {
  min-width: 0;
}
fieldset {
  border: 0;
  padding: 0;
  margin: 0;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  clip-path: inset(50%);
  overflow: hidden;
}
.panel-heading {
  align-items: flex-start;
  margin-bottom: 6px;
}
.badge {
  white-space: nowrap;
}
.hint,
.method small,
.ready {
  font-size: 12px;
  color: var(--muted);
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.method-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 20px;
}
.method {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--border);
  border-radius: 12px;
  cursor: pointer;
}
.method:hover,
.method.selected {
  border-color: var(--accent);
}
.method.selected {
  background: var(--accent-soft);
  box-shadow: 0 0 0 1px var(--accent);
}
.method input {
  width: 16px;
  height: 16px;
  margin-top: 2px;
  accent-color: var(--accent);
  flex-shrink: 0;
}
.method strong,
legend {
  display: block;
  font-size: 14px;
  font-weight: 600;
}
.method small {
  display: block;
  margin-top: 4px;
  font-size: 11px;
  line-height: 1.5;
}
.method strong {
  font-size: 12px;
}
@media (min-width: 1024px) {
  .method-grid {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}
.section {
  margin-top: 24px;
  padding-top: 20px;
  border-top: 1px solid var(--border);
}
legend {
  float: left;
  width: 100%;
  margin-bottom: 12px;
}
legend + * {
  clear: both;
}
.section .hint {
  margin: 6px 0 14px;
}
.question {
  display: grid;
  grid-template-columns: 1fr 1fr auto;
  gap: 14px;
  align-items: start;
  margin-bottom: 14px;
}
.question .icon-btn {
  margin-top: 28px;
}
.question textarea {
  min-height: 70px;
}
.validity {
  display: flex;
  gap: 20px;
  align-items: center;
}
.validity input {
  width: 130px;
}
.validity .hint {
  margin: 0;
}
.ready {
  color: var(--accent);
}
.form-actions {
  align-items: center;
  flex-wrap: wrap;
}
.form-actions p {
  margin-right: auto;
}
@media (max-width: 700px) {
  .method-grid {
    grid-template-columns: 1fr;
    gap: 9px;
  }
  .method {
    padding: 13px;
  }
  .validity {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }
  .validity input,
  .form-actions .btn {
    width: 100%;
  }
  .question {
    grid-template-columns: 1fr auto;
    gap: 9px;
  }
  .question .field:nth-child(2) {
    grid-area: 2/1/3/3;
  }
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>
