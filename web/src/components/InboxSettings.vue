<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Save, ArrowUpRight } from 'lucide-vue-next'
import PublicCard from './PublicCard.vue'
import { useWorkspace } from '../stores/workspace'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'
import type { Bot } from '../types'

interface Settings {
  presence: string
  busy: string
  offline: string
  cooldown: number
  first_link: boolean
  normalize: boolean
  observe_minutes: number
  local_ml: boolean
  ml_threshold: number
  published: boolean
  title: string
  introduction: string
  hours: string
  button: string
  color: string
}
const props = defineProps<{ bot: Bot }>()
const work = useWorkspace()
const states = [
  { key: 'online', label: '在线接待', color: '#10b981' },
  { key: 'busy', label: '忙碌中', color: '#f59e0b' },
  { key: 'offline', label: '已离线', color: '#64748b' },
]
const path = '/api/bots/' + props.bot.id + '/inbox/settings'
const address = location.origin + '/p/' + props.bot.bot_uid
const form = ref<Settings>()
const initial = ref<Settings>()
const live = ref(false)
const { busy, error, run } = useFeedback()
function update(save = false) {
  return run(
    async () => {
      const result = await api<Settings>(
        path,
        save ? 'PUT' : 'GET',
        save ? { ...form.value, expected: initial.value } : undefined,
      )
      if (save) void work.reload()
      live.value = result.published
      initial.value = { ...result }
      form.value = result
    },
    save ? '已保存接待设置' : '',
  )
}
onMounted(() => update())
</script>
<template>
  <form class="stack" @submit.prevent="update(true)">
    <p v-if="error" class="notice error" role="alert">
      {{ error }} <button class="btn small" type="button" @click="update()">重新读取</button>
    </p>
    <fieldset v-if="form" class="grid lg:grid-cols-12 gap-5 miniapp-stack" :disabled="busy">
      <div class="stack min-w-0 lg:col-span-7">
        <section class="panel">
          <div class="panel-heading">
            <div>
              <h2>接待状态与自动应答</h2>
              <p>不同状态可配置独立回复文案，避免重复打扰访客。</p>
            </div>
            <label class="flex items-center gap-1.5 text-xs muted"
              >回复间隔
              <input
                class="w-16 px-2 py-1 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-center font-mono"
                type="number"
                v-model.number="form.cooldown"
                required
                min="1"
                max="1440"
              />分钟
            </label>
          </div>
          <div class="grid grid-cols-3 gap-2 mb-4">
            <button
              v-for="state in states"
              :key="state.key"
              type="button"
              class="presence"
              :style="{ '--tone': state.color }"
              :aria-pressed="form.presence === state.key"
              @click="form.presence = state.key"
            >
              <span class="size-2 rounded-full" :style="{ background: state.color }" />{{ state.label }}
            </button>
          </div>
          <div class="form-grid">
            <label class="field">忙碌回复<textarea v-model="form.busy" maxlength="1024" required /></label>
            <label class="field">离线回复<textarea v-model="form.offline" maxlength="1024" required /></label>
          </div>
        </section>
        <section class="panel">
          <div class="panel-heading">
            <div>
              <h2>本地防广告</h2>
              <p>在 AI 之前检查。命中的内容进入收件箱的「拦截箱」，可直接放行。</p>
            </div>
          </div>
          <div class="form-grid">
            <label class="check-field"
              ><input type="checkbox" v-model="form.first_link" />拦截陌生人首条外链</label
            >
            <label class="check-field"
              ><input type="checkbox" v-model="form.normalize" />去除零宽字符、空格及符号后再匹配垃圾词</label
            >
            <label class="field"
              >新访客观察期（分钟）<input
                type="number"
                v-model.number="form.observe_minutes"
                min="0"
                max="10080"
                required
              />
              <small>从首次正常收件起，暂扣链接、@ 提及、转发和媒体。0 表示关闭。</small></label
            >
            <div class="stack">
              <label class="check-field"
                ><input type="checkbox" v-model="form.local_ml" />本地机器学习防广告</label
              >
              <label v-if="form.local_ml" class="field"
                >拦截分数（50–100）<input
                  type="number"
                  v-model.number="form.ml_threshold"
                  min="50"
                  max="100"
                  required
              /></label>
              <small class="muted">本地朴素贝叶斯模型使用内置样本和最近 200 次人工标注。放行计为正常样本。</small>
            </div>
          </div>
        </section>
        <section class="panel">
          <div class="panel-heading">
            <div>
              <h2>访客主页</h2>
              <p>发布后任何人均可访问。访客发送 /start 时会看到主页介绍和入口，关闭后恢复默认欢迎语。</p>
            </div>
            <label class="check-field"><input type="checkbox" v-model="form.published" />公开主页</label>
          </div>
          <div class="form-grid">
            <small class="muted full"
              >访客发送私信后，还可通过 /profile 修改仅向接待人员展示的个人昵称和介绍。</small
            >
            <label class="field"
              >显示名称<input v-model="form.title" :placeholder="bot.tg_bot_name" maxlength="60"
            /></label>
            <label class="field"
              >接待时间<input v-model="form.hours" placeholder="工作日 09:00 – 18:00" maxlength="100"
            /></label>
            <label class="field full"
              >个人介绍<textarea
                v-model="form.introduction"
                maxlength="1000"
                placeholder="介绍你能提供的帮助和预计回复时间"
              />
            </label>
            <label class="field">私聊按钮<input v-model="form.button" required maxlength="30" /></label>
            <label class="field"
              >主题色<select v-model="form.color">
                <option value="teal">松绿</option>
                <option value="blue">深蓝</option>
                <option value="violet">紫罗兰</option>
                <option value="rose">玫瑰</option>
              </select></label
            >
          </div>
          <a v-if="live" class="btn link mt" :href="address" target="_blank" rel="noopener noreferrer"
            >{{ address }} <ArrowUpRight :size="15"
          /></a>
        </section>
        <div class="row">
          <button class="btn primary"><Save :size="15" />保存全部</button>
        </div>
      </div>
      <aside class="lg:col-span-5 min-w-0">
        <div class="panel sticky top-0 space-y-4">
          <h2>访客主页实时预览</h2>
          <PublicCard :page="form" :name="bot.tg_bot_name" :username="bot.tg_bot_username" />
          <p class="text-xs muted">
            {{ form.published ? '保存后，机器人运行时可公开访问。' : '当前仅预览，尚未开启公开主页。' }}
          </p>
        </div>
      </aside>
    </fieldset>
  </form>
</template>
<style scoped>
fieldset {
  border: none;
  margin: 0;
  padding: 0;
  min-width: 0;
}
.panel-heading {
  flex-wrap: wrap;
}
.panel-heading p,
small {
  line-height: 1.7;
}
.link {
  white-space: normal;
  overflow-wrap: anywhere;
  max-width: 100%;
  height: auto;
}
.presence {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border-radius: 12px;
  padding: 10px 2px;
  font-weight: 600;
  font-size: 12px;
  border: 1px solid var(--border);
}
.presence[aria-pressed='true'] {
  border-color: var(--tone);
  box-shadow: 0 0 0 1px var(--tone);
  background: color-mix(in srgb, var(--tone) 9%, var(--panel));
  color: color-mix(in srgb, var(--tone) 65%, var(--text));
}
</style>
