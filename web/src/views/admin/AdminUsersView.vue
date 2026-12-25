<script setup lang="ts">
import ConsoleModal from '../../components/ConsoleModal.vue'
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { UserPlus, Search, ShieldCheck, X } from 'lucide-vue-next'
import { api } from '../../api/client'
import { useFeedback } from '../../composables/feedback'
import { useAuth } from '../../stores/auth'
import type { User } from '../../types'

type Account = User & { created_at: number }
const auth = useAuth()
const router = useRouter()
const { busy, error, run } = useFeedback()
const users = ref<Account[]>([])
const query = ref('')
const page = ref(1)
const pageSize = 25
const hasNext = ref(false)

const editing = ref(false)
const target = ref<Account>()
const removing = ref(false)
const confirmation = ref('')
const form = reactive({ username: '', password: '', display_name: '', role: 'user', max_bots: 3 })

async function load(next = page.value): Promise<void> {
  const params = new URLSearchParams({
    q: query.value.trim(),
    limit: String(pageSize + 1),
    offset: String((next - 1) * pageSize),
  })
  const rows = await api<Account[]>('/api/admin/users?' + params)
  if (!rows.length && next > 1) return load(1)
  page.value = next
  hasNext.value = rows.length > pageSize
  users.value = rows.slice(0, pageSize)
}

function close() {
  editing.value = false
  target.value = undefined
  form.password = ''
  removing.value = false
  confirmation.value = ''
}

async function open(user?: Account) {
  close()
  error.value = ''
  target.value = user
  Object.assign(form, {
    display_name: user?.display_name ?? '',
    username: user?.username ?? '',
    role: user?.role ?? 'user',
    max_bots: user?.max_bots ?? 3,
  })
  editing.value = true
}

async function toggle(user: Account) {
  await run(async () => {
    await api('/api/admin/users/' + user.id, 'PUT', { is_active: !user.is_active })
    await load()
  }, '用户状态已更新')
}

async function save() {
  const user = target.value
  await run(
    async () => {
      if (user) {
        const changes: Partial<Pick<User, 'display_name' | 'role' | 'max_bots'>> & { new_password?: string } = {}
        if (form.display_name !== user.display_name) changes.display_name = form.display_name
        if (form.role !== user.role) changes.role = form.role === 'admin' ? 'admin' : 'user'
        if (form.max_bots !== user.max_bots) changes.max_bots = form.max_bots
        if (form.password) changes.new_password = form.password
        if (Object.keys(changes).length) await api('/api/admin/users/' + user.id, 'PUT', changes)
      } else {
        await api('/api/admin/users', 'POST', form)
        query.value = ''
      }
      close()
      if (user && user.id === auth.user?.id) {
        await auth.refresh()
        if (auth.user?.role !== 'admin') {
          await router.replace('/')
          return
        }
      }
      await load(user ? page.value : 1)
    },
    user ? '用户信息已保存' : '用户已创建',
  )
}

async function remove() {
  const user = target.value
  if (!user || user.id === auth.user?.id || confirmation.value !== String(user.id)) return
  await run(async () => {
    try {
      await api('/api/admin/users/' + user.id, 'DELETE')
    } finally {
      close()
      await load()
    }
  }, '用户已删除')
}

onMounted(() => run(() => load()))
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">ADMINISTRATION</div>
      <h1>用户管理</h1>
      <p>管理平台用户的角色、状态和机器人配额。</p>
    </div>
    <button class="btn primary" :disabled="busy" @click="open()"><UserPlus :size="16" />创建用户</button>
  </div>
  <div v-if="error" class="notice error mb" role="alert">{{ error }}</div>
  <ConsoleModal v-if="editing" label="账户管理" :busy="busy" @close="close" v-slot="{ dismiss }">
    <section class="p-5">
      <p v-if="error" class="notice error mb">{{ error }}</p>
      <div class="panel-heading">
        <div>
          <h2>{{ target ? '编辑用户' : '创建用户' }}</h2>
          <p v-if="target">{{ target.username || 'Telegram 用户' }} · ID {{ target.id }}</p>
          <p v-else>用户可使用用户名和初始密码登录。</p>
        </div>
        <button class="icon-btn" aria-label="关闭" :disabled="busy" @click="dismiss"><X :size="17" /></button>
      </div>
      <form v-if="target && removing" @submit.prevent="remove">
        <p class="notice error mb">
          将永久删除 {{ target.display_name }} 的账户，以及名下
          {{ target.bot_count }} 台机器人的配置、访客和消息记录。此操作无法撤销。
        </p>
        <label class="field"
          >输入用户 ID {{ target.id }} 确认删除
          <input v-model.trim="confirmation" required inputmode="numeric" autocomplete="off" />
        </label>
        <div class="form-actions">
          <button
            type="button"
            class="btn"
            :disabled="busy"
            @click="removing = false; confirmation = ''"
          >
            取消
          </button>
          <button class="btn danger" :disabled="busy || confirmation !== String(target.id)">确认删除</button>
        </div>
      </form>
      <form v-else @submit.prevent="save">
        <div class="form-grid">
          <label class="field">显示名称<input v-model.trim="form.display_name" required maxlength="120" /></label>
          <label v-if="!target" class="field"
            >用户名<input
              v-model.trim="form.username"
              required
              minlength="3"
              maxlength="64"
              autocomplete="username"
          /></label>
          <label v-if="!target || target.username" class="field"
            >{{ target ? '重置密码' : '初始密码' }}
            <input
              v-model="form.password"
              :required="!target"
              type="password"
              minlength="8"
              maxlength="256"
              :placeholder="target ? '留空保留原密码' : '至少 8 个字符'"
              autocomplete="new-password"
            />
          </label>
          <label class="field"
            >角色
            <select v-model="form.role">
              <option value="user">普通用户</option>
              <option value="admin">管理员</option>
            </select>
          </label>
          <label v-if="form.role === 'user'" class="field"
            >机器人上限
            <input v-model.number="form.max_bots" type="number" required min="0" max="100" />
          </label>
          <p v-else class="notice">管理员可管理所有用户和机器人，接入数量不限。</p>
        </div>
        <div class="form-actions wrap">
          <button
            v-if="target && target.id !== auth.user?.id"
            type="button"
            class="btn danger remove"
            :disabled="busy"
            @click="removing = true"
          >
            删除用户
          </button>
          <button type="button" class="btn" :disabled="busy" @click="dismiss">取消</button>
          <button class="btn primary" :disabled="busy">{{ target ? '保存修改' : '创建' }}</button>
        </div>
      </form>
    </section>
  </ConsoleModal>
  <div class="panel">
    <div class="panel-heading">
      <h2>用户列表</h2>
      <form class="row search" @submit.prevent="run(() => load(1))">
        <input
          v-model="query"
          type="search"
          class="search-input"
          aria-label="搜索用户"
          placeholder="搜索用户名或名称"
        />
        <button class="btn" :disabled="busy"><Search :size="15" />搜索</button>
      </form>
    </div>
    <div class="table-wrap">
      <table class="data-table">
        <thead>
          <tr>
            <th>用户</th>
            <th>角色</th>
            <th>机器人</th>
            <th>状态</th>
            <th>创建时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="user in users" :key="user.id">
            <td>
              <div class="row">
                <span class="avatar small">{{ user.display_name.slice(0, 1) }}</span>
                <div>
                  <strong>{{ user.display_name }}</strong
                  ><small>{{ user.username || 'Telegram 用户' }} · ID {{ user.id }}</small>
                </div>
              </div>
            </td>
            <td>
              <span class="badge" :class="{ running: user.role === 'admin' }"
                ><ShieldCheck v-if="user.role === 'admin'" :size="12" />{{
                  user.role === 'admin' ? '管理员' : '用户'
                }}</span
              >
            </td>
            <td>
              <span class="mobile-only">机器人 </span>{{ user.bot_count }} /
              {{ user.role === 'admin' ? '∞' : user.max_bots }}
            </td>
            <td>
              <span class="badge" :class="user.is_active ? 'running' : 'error'">{{
                user.is_active ? '正常' : '已停用'
              }}</span>
            </td>
            <td>{{ new Date(user.created_at * 1000).toLocaleDateString() }}</td>
            <td>
              <div class="row gap-sm">
                <button class="btn small" :disabled="busy" @click="open(user)">编辑</button>
                <button v-if="user.id !== auth.user?.id" class="btn small" :disabled="busy" @click="toggle(user)">
                  {{ user.is_active ? '停用' : '启用' }}
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p v-if="!users.length" class="empty">{{ busy ? '正在读取用户…' : '没有符合条件的用户。' }}</p>
    <div v-if="page > 1 || hasNext" class="pagination">
      <button class="btn small" :disabled="busy || page === 1" @click="run(() => load(page - 1))">上一页</button>
      <span>第 {{ page }} 页</span>
      <button class="btn small" :disabled="busy || !hasNext" @click="run(() => load(page + 1))">下一页</button>
    </div>
  </div>
</template>

<style scoped>
.search {
  min-width: 0;
}
.remove {
  margin-right: auto;
}
.mobile-only {
  display: none;
}
.data-table small {
  display: block;
  margin-top: 4px;
}
@media (max-width: 730px) {
  .panel-heading {
    flex-wrap: wrap;
  }
  .data-table thead,
  .data-table td:nth-child(5) {
    display: none;
  }
  .data-table,
  .data-table tbody {
    display: block;
  }
  .data-table tr {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    border-bottom: 1px solid var(--border);
    padding: 14px 0;
  }
  .data-table td {
    border: 0;
    padding: 0;
    min-width: 0;
    white-space: normal;
    overflow-wrap: anywhere;
  }
  .data-table td:first-child {
    flex: 1 0 100%;
  }
  .data-table td:last-child {
    margin-left: auto;
  }
  .data-table td .btn {
    font-size: 12px;
  }
  .mobile-only {
    display: inline;
  }
}
</style>
