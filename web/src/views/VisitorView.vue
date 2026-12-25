<script setup lang="ts">
import { onMounted, ref } from 'vue'
import VisitorFields from '../components/VisitorFields.vue'
import PublicCard from '../components/PublicCard.vue'
import { ShieldCheck } from 'lucide-vue-next'

interface Profile {
  name: string
  username: string
  introduction: string
  hours: string
  button: string
  color: string
  presence: 'online' | 'busy' | 'offline'
}
interface Task {
  method: 'slider' | 'turnstile'
  sitekey?: string
  image?: string
}
const [, view, id] = location.pathname.split('/')
const token = location.hash.slice(1)
document.title = view === 'visitor' ? '我的个人主页' : view === 'p' ? '访客主页' : '访客验证'
const page = ref<Profile>()
const personal = ref<{ nickname: string; bio: string; color: string }>()
async function editProfile(save = false) {
  sending.value = true
  warning.value = ''
  try {
    const result = await fetch('/api/public/visitor/' + id, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ challenge: token, profile: save ? personal.value : undefined }),
    })
    const data = await result.json()
    if (!result.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '请重新发送 /profile')
    personal.value = data
    done.value = save
  } catch (e) {
    warning.value = (e as Error).message
  } finally {
    sending.value = false
  }
}
const task = ref<Task>()
const warning = ref('')
const done = ref(false)
const expired = ref(false)
const position = ref(16)
const sending = ref(false)

let widget: { render: (el: string, params: object) => void; reset: () => void } | undefined

async function request(answer?: string) {
  if (!/^[0-9a-f]{32}$/.test(id)) throw new Error('无效地址')
  const result =
    view === 'p'
      ? await fetch('/api/public/pages/' + id)
      : await fetch('/api/public/verify/' + id, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ challenge: token, answer }),
        })
  const data = await result.json()
  if (!result.ok) {
    expired.value = result.status === 410
    throw new Error(typeof data.detail === 'string' ? data.detail : '链接无效，请返回 Telegram 重新发送消息')
  }
  return data
}
async function submit(answer: string) {
  if (sending.value || done.value) return
  sending.value = true
  warning.value = ''
  try {
    await request(answer)
    done.value = true
  } catch (e) {
    warning.value = (e as Error).message
    position.value = 16
    if (!expired.value) widget?.reset()
  } finally {
    sending.value = false
  }
}
onMounted(async () => {
  try {
    if (view === 'visitor') {
      await editProfile()
      return
    }
    if (view === 'p') {
      const profile: Profile = await request()
      page.value = profile
      document.title = profile.name
      return
    }
    const data: Task = await request()
    task.value = data
    if (data.method === 'turnstile') {
      const script = document.createElement('script')
      script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit'
      script.onload = () => {
        widget = (window as any).turnstile
        widget?.render('#verification', {
          sitekey: data.sitekey,
          action: 'visitor',
          cData: token,
          callback: submit,
          size: 'flexible',
          'error-callback': () => {
            warning.value = '验证加载失败，请刷新重试'
          },
        })
      }
      script.onerror = () => {
        warning.value = '无法加载 Turnstile，请检查网络后刷新'
      }
      document.head.appendChild(script)
    }
  } catch (e) {
    warning.value = (e as Error).message
  }
})
</script>
<template>
  <main class="visitor animate-fade">
    <PublicCard
      v-if="page"
      class="w-full max-w-sm animate-fade"
      :name="page.name"
      :username="page.username"
      :page="page"
    />
    <article v-else-if="view === 'visitor'" :class="['panel', personal?.color]">
      <template v-if="personal">
        <div class="portrait">{{ Array.from(personal.nickname)[0] || '我' }}</div>
        <h2>{{ personal.nickname || '我的个人主页' }}</h2>
        <p class="intro">{{ personal.bio }}</p>
        <p v-if="done" class="notice">已保存。返回 Telegram 继续聊天，发送 /profile 可再次修改。</p>
        <form v-else class="stack" @submit.prevent="editProfile(true)">
          <small>资料将展示给当前机器人的接待人员。链接 5 分钟内有效。</small>
          <VisitorFields v-model="personal" />
          <button class="btn primary" :disabled="sending">保存个人主页</button>
        </form>
      </template>
      <p v-if="warning" role="alert" class="notice error">{{ warning }}</p>
    </article>
    <article v-else class="panel">
      <ShieldCheck :size="36" class="shield" />
      <h2 v-if="done">验证成功，可以返回 Telegram 了</h2>
      <template v-else-if="!expired && view === 'verify'">
        <h2>访客验证</h2>
        <form v-if="task?.method === 'slider'" @submit.prevent="submit(String(position))">
          <p>拖动下方滑块，让白色拼块盖住深色缺口。</p>
          <div class="puzzle">
            <img :src="'data:image/png;base64,' + task.image" alt="滑块拼图" />
            <i :style="{ left: (position - 16) / 3.2 + '%' }"></i>
          </div>
          <input type="range" aria-label="移动拼块" min="16" max="304" v-model.number="position" />
          <button class="btn primary" :disabled="sending">{{ sending ? '验证中…' : '确认位置' }}</button>
        </form>
        <div id="verification"></div>
      </template>
      <p v-if="warning" class="notice error" role="alert">{{ warning }}</p>
      <p v-else-if="!done && !task" class="muted">加载中…</p>
    </article>
  </main>
</template>
<style scoped>
.visitor {
  min-height: 100dvh;
  display: grid;
  place-items: center;
  background: linear-gradient(155deg, var(--accent-soft), var(--bg) 55%);
  padding: 16px;
}
.panel {
  width: min(100%, 430px);
  min-width: 0;
  text-align: center;
  box-shadow: 0 16px 60px #162c3610;
  padding: 32px 22px;
  display: grid;
  gap: 18px;
  overflow-wrap: anywhere;
}
.portrait {
  margin: auto;
  border-radius: 22px;
  background: var(--accent);
  color: white;
  width: 76px;
  line-height: 76px;
  font-size: 32px;
}
.blue {
  --accent: #2358bc;
}
.violet {
  --accent: #6748bc;
}
.rose {
  --accent: #ae355b;
}
.btn.primary {
  background: var(--accent);
  color: white;
}
.intro {
  white-space: pre-wrap;
  line-height: 1.8;
}
.shield {
  margin: auto;
  color: var(--accent);
}
.puzzle {
  position: relative;
  margin: 18px auto 8px;
  overflow: hidden;
  border-radius: 12px;
}
.puzzle img {
  width: 100%;
}
i {
  position: absolute;
  top: 33.333%;
  height: 33.333%;
  width: 10%;
  background: #fffe;
  box-shadow: 0 1px 4px #1235;
}
i:before {
  content: '';
  position: absolute;
  left: 31.25%;
  width: 37.5%;
  height: 37.5%;
  top: -18.75%;
  border-radius: 50%;
  background: white;
}
input[type='range'] {
  width: 100%;
  padding: 0;
  accent-color: var(--accent);
  margin-bottom: 18px;
  cursor: grab;
}
form .btn {
  width: 100%;
}
</style>
