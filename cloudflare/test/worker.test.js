import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync } from 'node:fs'
import { migrate } from './migrate.js'
import { randomBytes, createHmac, createHash } from 'node:crypto'
import { crc32, inflateSync } from 'node:zlib'
import { Miniflare, convertV4MiniflareOptions } from 'miniflare'
import initSqlJs from 'sql.js'
import { zipSync, strToU8 } from 'fflate'
import { pbkdf2Sync, createCipheriv } from 'node:crypto'
import { convertSite } from '../scripts/migrate-site.js'
import { convertTables, unpack } from '../ui/snapshot.js'

const origin = 'https://inbox.example.org'
const password = 'test-only-long-password',
  token = '123456:' + 'A'.repeat(35),
  master = '777777:' + 'M'.repeat(35)
const aiRequests = []
const hooks = new Map(),
  calls = []
let fail = false,
  admin = '',
  user = '',
  db
const modules = ['index.js', ...readdirSync('src').filter((n) => n !== 'index.js' && n.endsWith('.js'))]
const options = () =>
  convertV4MiniflareOptions({
    modules: modules.map((n) => ({ type: 'ESModule', path: 'src/' + n })),
    compatibilityDate: '2026-06-01',
    cf: false,
    bindings: {
      ADMIN_PASSWORD: password,
      TOKEN_KEY: key,
      MASTER_BOT_TOKEN: master,
      TURNSTILE_SITE_KEY: 'site',
      TURNSTILE_SECRET_KEY: 'secret',
    },
    d1Databases: ['DB'],
    serviceBindings: {
      ASSETS: (req) => new URL(req.url).pathname === '/version.json'
        ? Response.json({ version: 'test', commit: 'a'.repeat(40) })
        : new Response('', { status: 404 }),
    },
    async outboundService(req) {
      const url = new URL(req.url)
      if (url.hostname === 'api.github.com' && url.pathname.endsWith('/git/ref/heads/main'))
        return Response.json({ object: { sha: 'a'.repeat(40) } })
      if (url.hostname === 'api.openai.com' || url.href === 'https://ai.gateway.com/v1/chat/completions') {
        aiRequests.push((await req.json()).messages[0].content)
        return Response.json({
          choices: [
            { message: { content: JSON.stringify({ score: 5, language: 'en', translation: '你好' }) } },
          ],
        })
      }
      if (url.hostname === 'challenges.cloudflare.com')
        return Response.json({
          success: true,
          action: 'visitor',
          hostname: 'inbox.example.org',
          cdata: challengeToken,
        })
      if (url.hostname === 'guard.example.org')
        return Response.json({
          token: 'ticket',
          verification_url: 'https://guard.example.org/check',
          completed: true,
        })
      if (url.pathname.includes('/file/bot')) return new Response(new Uint8Array([1, 2, 3]))
      const [, id, method] = url.pathname.match(/^\/bot(\d+):[\w-]+\/(\w+)$/)
      const body = req.headers.get('Content-Type').includes('multipart')
        ? Object.fromEntries(await req.formData())
        : await req.json()
      calls.push({ id: Number(id), method, ...body })
      if (fail || (method === 'getChatMember' && body.user_id === 983))
        return Response.json({ ok: false, error_code: 403 })
      if (method === 'setWebhook') hooks.set(Number(id), body)
      const out = {
        getMe: { id: Number(id), username: 'support' + id + '_bot', first_name: '测试机器人' },
        getWebhookInfo: hooks.get(Number(id)),
        getChat: { is_forum: true, title: '话题群' },
        getChatMember: { status: body.user_id === 982 ? 'member' : 'administrator', can_manage_topics: true, can_delete_messages: true },
        createForumTopic: { message_thread_id: 100 + calls.length },
        getFile: { file_path: 'photos/test.jpg' },
      }
      return Response.json({
        ok: true,
        result: out[method] || { message_id: 1000 + calls.length, photo: [{ file_id: 'uploaded' }] },
      })
    },
  })
const key = randomBytes(32).toString('base64')
let challengeToken = ''
const mf = new Miniflare(options())
before(async () => {
  db = await migrate(mf)
})
after(() => mf.dispose())
async function call(
  path,
  body,
  status = 200,
  method = body ? 'POST' : 'GET',
  session = admin,
  extra = {},
  instance = mf,
) {
  const form = body instanceof FormData
  const upload = form ? new Response(body) : null
  const response = await instance.dispatchFetch(origin + path, {
    method,
    headers: {
      'Content-Type': upload?.headers.get('content-type') || 'application/json',
      origin,
      Authorization: 'Bearer ' + session,
      ...extra,
    },
    body: form ? await upload.arrayBuffer() : JSON.stringify(body),
  })
  if (response.status === 204) {
    assert.equal(status, 204)
    return
  }
  const result = response.headers.get('Content-Type')?.includes('json')
    ? await response.json()
    : new Uint8Array(await response.arrayBuffer())
  assert.equal(response.status, status, path + ' ' + JSON.stringify(result).slice(0, 350))
  return result
}
const post = (p, b = {}, status) => call(p, b, status)
const put = (p, b, status) => call(p, b, status, 'PUT')
const base = '/api/bots/123456',
  inbox = base + '/inbox'
let seq = 10
const hook = (update, id = 123456, status = 200) =>
  call('/webhook/' + id, update, status, 'POST', '', {
    'X-Telegram-Bot-Api-Secret-Token': hooks.get(id === 'master' ? 777777 : id).secret_token,
  })
const message = (uid, text, extra = {}) => ({
  chat: { type: 'private', id: uid },
  from: { id: uid, first_name: '访客' + uid },
  text,
  message_id: ++seq,
  ...extra,
})
const deliver = (msg, id = 123456) => hook({ update_id: ++seq, message: msg }, id)
const incoming = (uid, text, extra, id) => deliver(message(uid, text, extra), id)
const session = async (instance = mf) =>
  (await call('/api/auth/login', { username: 'admin', password }, 200, 'POST', '', {}, instance)).access_token
const form = (values) => {
  const f = new FormData()
  for (const [key, value] of Object.entries(values)) f.set(key, value)
  return f
}

test('cf.1 原有收件箱和管理员归属迁移', async () => {
  const prior = new Miniflare(options())
  try {
    const d = await migrate(prior, true)
    assert.equal((await d.prepare('SELECT * FROM events').first()).body, 'from cf1')
    assert.equal((await d.prepare('SELECT * FROM bots').first()).account, 1)
    assert.equal((await d.prepare('SELECT pending FROM inbox_state').first()).pending, 1)
    assert.equal((await d.prepare('SELECT incoming FROM traffic').first()).incoming, 1)
  } finally {
    await prior.dispose()
  }
})
test('cf.2 升级时重建不同收件范围的计数，按本地午夜归入统计', async () => {
  const prior = new Miniflare(options())
  const offset = 20700
  const midnight = Math.floor((Date.now() / 1000 + offset) / 86400) * 86400 - offset
  try {
    const d = await migrate(prior, false, async (old) => {
      await old
        .prepare("INSERT INTO bots(id,username,uid,token,connected) VALUES(123456,'demo','prior','token',1)")
        .run()
      await old
        .prepare("INSERT INTO settings(bot,name,data) VALUES(123456,'general',?)")
        .bind(JSON.stringify({ time_zone: 'Asia/Kathmandu' }))
        .run()
      await old.prepare('INSERT INTO visitors(bot,scope,uid) VALUES(123456,0,10),(123456,-200,10)').run()
      await old.prepare('INSERT INTO visitors(bot,scope,uid,banned,incoming) VALUES(123456,0,11,1,5)').run()
      await old
        .prepare(
          `INSERT INTO events(bot,scope,uid,origin,mid,created) VALUES
       (123456,0,10,'in',10,?),(123456,0,10,'hold',11,?),(123456,-200,10,'in',5,?),(123456,-200,10,'panel',6,?)`,
        )
        .bind(midnight - 1, midnight, midnight, midnight)
        .run()
    })
    const auth = await session(prior)
    const read = (path) => call(base + path, undefined, 200, 'GET', auth, {}, prior)
    const page = await read('/inbox/sync?scope=0')
    assert.equal(page.contacts.holds, 1)
    assert.equal(page.pending, 1)
    const metrics = await read('/stats')
    assert.equal(metrics.daily.at(-2).incoming, 1)
    assert.equal(metrics.incoming_today, 0)
    assert.equal(metrics.blocked_today, 1)
    assert.deepEqual(await d.prepare('SELECT holds,pending FROM inbox_state WHERE scope=-200').first(), {
      holds: 0,
      pending: 0,
    })
    await d.prepare("UPDATE events SET origin='in' WHERE scope=0 AND mid=11").run()
    const released = await read('/stats')
    assert.equal(released.blocked_today, 0)
    assert.equal(released.incoming_today, 1)
    assert.equal((await read('/inbox/sync?scope=0&since=' + page.version)).contacts.holds, 0)
  } finally {
    await prior.dispose()
  }
})
test('管理员登录、跨站请求保护和注册策略', async () => {
  await call('/api/bots', undefined, 401)
  await call('/api/auth/login', { password }, 403, 'POST', '', { origin: 'https://bad.example' })
  await post('/api/auth/login', { username: 'admin', password: 'bad' }, 401)
  admin = await session()
  assert.equal((await call('/api/auth/me')).role, 'admin')
  assert.equal((await call('/api/auth/public-config')).registration_mode, 'invite_only')
  await post('/api/auth/register', { username: 'guest', password }, 428)
  const [invite] = await post('/api/admin/invites', { count: 1, max_uses: 1 })
  const create = (name) => post('/api/auth/register', { username: name, password, invite_code: invite.code })
  user = (await create('guest')).access_token
  await post('/api/auth/register', { username: 'second', password, invite_code: invite.code }, 403)
  await call('/api/admin/users', undefined, 403, 'GET', user)
  await call('/api/admin/version', undefined, 403, 'GET', user)
  assert.equal((await call('/api/admin/version')).status, 'current')
  assert.equal((await call('/api/admin/invites'))[0].used_count, 1)
  await call('/api/admin/invites/' + invite.code, undefined, 204, 'DELETE')
  await put('/api/admin/settings', { registration_mode: 'closed', default_max_bots: 3 })
  await post('/api/auth/register', { username: 'new', password }, 403)
})
test('用户启停、资料修改、会话撤销和删除', async () => {
  const account = await post('/api/admin/users', { username: 'helper', password, display_name: '接待' })
  const access = (await post('/api/auth/login', { username: 'helper', password })).access_token
  await call('/api/auth/profile', { display_name: '客服' }, 200, 'PUT', access)
  assert.equal((await call('/api/admin/users?q=helper'))[0].display_name, '客服')
  await put('/api/admin/users/' + account.id, { is_active: false })
  await call('/api/auth/me', undefined, 401, 'GET', access)
  await call('/api/admin/users/' + account.id, undefined, 204, 'DELETE')
})
test('母机器人与 Telegram Widget、Mini App 签名和解绑', async () => {
  await call('/api/admin/master', undefined, 200, 'POST')
  await hook({ update_id: 1, message: message(2, '/start inv_abc') }, 'master')
  assert.match(calls.at(-1).reply_markup.inline_keyboard[0][0].web_app.url, /invite=abc/)
  const tg = { id: 909, first_name: '访客', auth_date: Math.floor(Date.now() / 1000) }
  const sign = (obj, key) =>
    createHmac('sha256', key)
      .update(
        Object.entries(obj)
          .map(([k, v]) => k + '=' + v)
          .sort()
          .join('\n'),
      )
      .digest('hex')
  await post('/api/auth/tg-widget', { tg_data: { ...tg, hash: 'bad' } }, 401)
  tg.hash = sign(tg, createHash('sha256').update(master).digest())
  await post('/api/auth/bind-tg', { tg_data: tg })
  assert.equal((await post('/api/auth/tg-widget', { tg_data: tg })).user.id, 1)
  const data = { auth_date: tg.auth_date, user: JSON.stringify({ id: 909, first_name: '访客' }) }
  data.hash = sign(data, createHmac('sha256', 'WebAppData').update(master).digest())
  assert.equal((await post('/api/auth/tma', { init_data: String(new URLSearchParams(data)) })).user.id, 1)
  await post('/api/auth/unbind-tg', { current_password: password })
})
test('接入、令牌加密、归属和 Webhook 校验', async () => {
  await post('/api/bots', { token: 'bad' }, 422)
  const result = await post('/api/bots', { token })
  assert.equal(result.status, 'pending_group')
  assert.match(result.bot_uid, /^[0-9a-f]{32}$/)
  assert.equal(hooks.get(123456).url, origin + '/webhook/123456')
  assert.notEqual((await db.prepare('SELECT token FROM bots').first()).token, token)
  await call(base, undefined, 404, 'GET', user)
  await post('/webhook/123456', {}, 403)
  await call('/api/bots', { token }, 409, 'POST', user)
  await put(base, { panel_only: true })
  assert.equal((await call('/api/bots'))[0].status, 'running')
})
test('并发重投去重、回复原文、追问与失败保护', async () => {
  const update = { update_id: 1, message: message(12, '你好') }
  await Promise.all([hook(update), hook(update)])
  const [{ id: through }] = (await call(inbox)).items
  assert.equal((await call(inbox + '/messages?uid=12')).items.length, 1)
  await incoming(12, '还有问题')
  await post(inbox + '/reply/99', { scope: 0, text: '不允许', through }, 409)
  await post(inbox + '/reply/12', { scope: 0, text: '第一条回复', through })
  assert.equal(calls.at(-1).chat_id, 12)
  assert.equal((await call(inbox)).items[0].pending, 1)
  fail = true
  try {
    await post(inbox + '/reply/12', { scope: 0, text: '失败' }, 403)
  } finally {
    fail = false
  }
  assert.equal((await call(inbox)).items[0].pending, 1)
  await post(inbox + '/reply/12', { scope: 0, text: '收到' })
  assert.equal((await call(inbox)).items[0].pending, 0)
})
test('一次性私聊绑定、按引用回复和隐私隔离', async () => {
  const command = '/start ' + new URL((await post(base + '/pair')).url).searchParams.get('start')
  await incoming(77, command)
  await incoming(78, command)
  assert.equal((await call(base)).relay_owner, 77)
  await incoming(13, undefined, { photo: [{ file_id: 'photo' }], caption: '附件' })
  assert.equal(calls.at(-1).chat_id, 77)
  const relay = 1000 + calls.length
  await incoming(12, '另一位')
  await incoming(77, '答复', { reply_to_message: { message_id: relay } })
  assert.equal(calls.at(-1).chat_id, 13)
  assert.equal(calls.at(-1).reply_markup, undefined)
  await post(base + '/unlink')
})
test('图片附件下载和网页上传', async () => {
  const entry = (await call(inbox + '/messages?kind=photos')).items[0]
  assert.equal((await call(inbox + '/photos/' + entry.id)).length, 3)
  await post(
    inbox + '/send-photo/13',
    form({ scope: 0, image: new Blob(['data'], { type: 'image/png' }), through: entry.id }),
  )
  assert.equal(calls.at(-1).method, 'sendPhoto')
})
test('欢迎语、自动回复、模板、在线状态与并发编辑', async () => {
  await put(base + '/general', { default_message: '欢迎' })
  await incoming(14, '/start test')
  assert.equal(calls.at(-1).text, '欢迎')
  const rule = await post(base + '/auto-responses', { key: 'hi', value: '你好' })
  await incoming(14, 'hi')
  assert.equal(calls.at(-1).text, '你好')
  await put(base + '/auto-responses/' + rule.id, { key: 'h.+', value: '正则', is_regex: true })
  await incoming(14, 'hello')
  assert.equal(calls.at(-1).text, '正则')
  await call(base + '/auto-responses/' + rule.id, undefined, 204, 'DELETE')
  await post(base + '/templates', { content: '常用回复' })
  const initial = await call(inbox + '/settings')
  await put(inbox + '/settings', {
    ...initial,
    expected: initial,
    presence: 'busy',
    published: true,
    title: '服务台',
  })
  await put(inbox + '/settings', { ...initial, expected: initial, presence: 'offline' }, 409)
  const filters = await put(inbox + '/settings', { normalize: true, expected: { normalize: false } })
  assert.equal(filters.presence, 'busy')
  assert.equal(filters.title, '服务台')
  assert.equal(filters.normalize, true)
  await put(inbox + '/settings', { normalize: false })
  await incoming(14, '售后')
  assert.equal(calls.at(-1).text, initial.busy)
  const uid = (await call(base)).bot_uid
  assert.equal((await call('/api/public/pages/' + uid)).name, '服务台')
  await put(inbox + '/settings', { presence: 'online' })
})
test('访客筛选、独立权限、备注、封禁、验证与个人主页', async () => {
  const path = base + '/visitors/14'
  await put(path + '/note', { note: '测试备注' })
  assert.equal((await call(base + '/visitors?tag=test&q=备注')).total, 1)
  await put(path + '/permissions', { link: 'deny' })
  await incoming(14, 'https://example.com')
  assert.match(calls.at(-1).text, /link/)
  await post(path + '/verify', { verified: true })
  await post(path + '/ban')
  assert.equal((await call(base + '/visitors?verified=true&banned=true')).total, 1)
  await post(path + '/unban')
  await incoming(14, '/profile')
  const url = new URL(calls.at(-1).reply_markup.inline_keyboard[0][0].url)
  const result = await post('/api/public' + url.pathname, {
    challenge: url.hash.slice(1),
    profile: { nickname: '星', bio: 'test', color: 'teal' },
  })
  assert.equal(result.nickname, '星')
  await post('/api/public' + url.pathname, { challenge: url.hash.slice(1) }, 410)
})
test('关键词审核放行、反馈和统计', async () => {
  const words = base + '/spam-keywords'
  const added = await post(words, { keywords: ['广告A', '广告B', '广告C'] })
  assert.deepEqual(await call(words, { keywords: added.slice(0, 2) }, 200, 'DELETE'), ['广告C'])
  assert.deepEqual(await call(words, { keywords: ['广告C'] }, 200, 'DELETE'), [])
  await post(base + '/spam-keywords', { keywords: 'spam' })
  await incoming(15, 'spam')
  const entry = (await call(inbox + '/messages?kind=hold')).items[0]
  assert.equal((await call(base + '/stats')).blocked_today, 1)
  await post(inbox + '/review/' + entry.id, { scope: 0, action: 'release', revision: entry.revision })
  const stats = await call(base + '/stats')
  assert.equal(stats.blocked_today, 0)
  assert.equal(stats.daily.length, 14)
  assert.equal((await call(inbox + '/messages?uid=15')).items[0].origin, 'in')
})
test('同步版本跟踪消息、编辑、备注、待回复和审核状态，隔离账号和收件范围', async () => {
  const path = inbox + '/sync?scope=0&kind=all'
  const poll = (version) => call(path + '&since=' + version)
  const initial = await call(path)
  assert.deepEqual(await poll(initial.version), { unchanged: true, version: initial.version })
  await call(path, undefined, 404, 'GET', user)
  await call(inbox + '/sync?scope=-10', undefined, 409)
  const m = message(239, '有新消息')
  await deliver(m)
  const arrived = await poll(initial.version)
  assert.equal(arrived.pending, initial.pending + 1)
  assert.equal(arrived.page.items[0].body, '有新消息')
  await hook({ update_id: ++seq, edited_message: { ...m, text: '改成链接 https://example.org' } })
  const edited = await poll(arrived.version)
  assert.equal(edited.page.items[0].id, arrived.page.items[0].id)
  assert.match(edited.page.items[0].body, /链接/)
  await put(base + '/visitors/239/note', { note: '客服备注' })
  const changed = await poll(edited.version)
  assert.equal(changed.contacts.items[0].note, '客服备注')
  const filtered = await call(inbox + '/sync?pending=true&kind=links&filter=客服备注&q=链接')
  assert.equal(filtered.contacts.items.length, 1)
  assert.equal(filtered.page.items[0].uid, 239)
  await post(base + '/visitors/239/ban')
  const banned = await call(inbox + '/sync?pending=true&since=' + filtered.version)
  assert.equal(banned.pending, initial.pending)
  assert.equal((await call(base + '/stats')).pending, initial.pending)
  assert.ok(!banned.contacts.items.some(r => r.uid === 239))
  const history = (await call(inbox + '?uid=239')).items[0]
  assert.equal(history.banned, 1)
  assert.equal(history.pending, 0)
  await post(base + '/visitors/239/unban')
  assert.equal((await poll(banned.version)).pending, initial.pending + 1)
  await post(inbox + '/reply/239', { scope: 0, text: '已读' })
  const replied = await poll(changed.version)
  assert.equal(replied.pending, initial.pending)
  assert.equal(replied.pending, (await call(base + '/stats')).pending)
  await incoming(239, 'spam')
  const held = await poll(replied.version)
  assert.equal(held.contacts.holds, initial.contacts.holds + 1)
  const ad = (await call(inbox + '/sync?kind=hold')).page.items[0]
  await post(inbox + '/review/' + ad.id, { scope: 0, revision: ad.revision, action: 'spam' })
  assert.equal((await poll(held.version)).contacts.holds, initial.contacts.holds)
  assert.equal((await call(base + '/stats')).blocked_today, 0)
})
test('全部已读按收件范围更新，不发消息、不改聊天记录和拦截箱', async () => {
  await incoming(825, 'first')
  await incoming(826, 'second')
  await incoming(825, 'spam')
  const before = await call(inbox + '/sync?scope=0')
  const sent = calls.length
  await post(inbox + '/read-all', { scope: -123 }, 409)
  assert.ok(before.pending >= 2)
  assert.equal((await post(inbox + '/read-all', { scope: 0 })).marked, before.pending)
  assert.equal((await post(inbox + '/read-all', { scope: 0 })).marked, 0)
  const after = await call(inbox + '/sync?scope=0&pending=true&since=' + before.version)
  assert.equal(after.pending, 0)
  assert.equal(after.contacts.items.length, 0)
  assert.equal(after.contacts.holds, before.contacts.holds)
  assert.deepEqual(after.page.items.map(r => r.id), before.page.items.map(r => r.id))
  assert.equal(calls.length, sent)
  await incoming(825, 'new')
  assert.equal((await call(base + '/stats')).pending, 1)
  const hold = (await call(inbox + '/messages?kind=hold&uid=825')).items[0]
  await post(inbox + '/review/' + hold.id, { scope: 0, revision: hold.revision, action: 'spam' })
})
test('AI 连接、双向翻译和加密密钥', async () => {
  const state = await call(base + '/ai')
  const config = { ...state.config, translation: true, moderation: true }
  const data = { config, revision: 0, api_key: 'testing-api-key' }
  await post(base + '/ai/test', data)
  const saved = await put(base + '/ai', data)
  assert.ok(saved.has_key && !JSON.stringify(saved).includes(data.api_key))
  await incoming(16, 'Hello')
  assert.equal((await call(inbox + '/messages?uid=16')).items[0].translation, '你好')
  await post(inbox + '/reply/16', { scope: 0, text: 'Test' })
  assert.equal(calls.at(-1).text, '你好')
  await put(base + '/ai', { config: state.config, clear_key: true, revision: 1 })
})

test('自定义 AI 地址支持测试、保存和实际翻译，切换地址不能复用密钥', async () => {
  const path = base + '/ai'
  const state = await call(path)
  const data = {
    config: { ...state.config, translation: true, base_url: 'https://ai.gateway.com/v1/chat/completions/' },
    revision: state.revision, api_key: 'test-only',
  }
  for (const base_url of ['http://ai.gateway.com', 'https://localhost', 'https://127.0.0.1',
    'https://[::1]', 'https://key@ai.gateway.com', 'https://ai.gateway.com/v1?key=x'])
    await post(path + '/test', { ...data, config: { ...data.config, base_url } }, 422)
  await post(path + '/test', data)
  const saved = await put(path, data)
  assert.equal(saved.config.base_url, 'https://ai.gateway.com/v1')
  assert.equal(saved.warning, null)
  await incoming(16, 'Hello again')
  assert.equal((await call(inbox + '/messages?uid=16')).items[0].translation, '你好')
  await post(path + '/test', { revision: saved.revision, config: state.config }, 422)
  await put(path, { revision: saved.revision, config: state.config, clear_key: true })
})

test('按标签广播并读取进度', async () => {
  const task = await post(base + '/broadcast', { text: '公告', tag_filter: 'test', group_id: 0 })
  assert.equal(task.total, 1)
  for (let i = 0; i < 20; i++) {
    const progress = await call(base + '/broadcast/' + task.task_id)
    if (progress.status === 'completed') {
      assert.equal(progress.sent, 1)
      return
    }
    await new Promise((r) => setTimeout(r, 15))
  }
  assert.fail('任务未完成')
})
test('单机器人和整站备份加密、错误密码和空库恢复', async () => {
  const file = await post(base + '/backup', { password })
  assert.equal(Buffer.from(file).slice(0, 4).toString(), 'BFC2')
  const standalone = new Miniflare(options())
  const site = new Miniflare(options())
  try {
    await migrate(standalone)
    const auth = await session(standalone)
    const upload = (p) => form({ owner_id: 1, token, password: p, backup: new Blob([file]) })
    await call('/api/admin/restore-bot', upload('incorrect-secret'), 422, 'POST', auth, {}, standalone)
    const bot = await call('/api/admin/restore-bot', upload(password), 200, 'POST', auth, {}, standalone)
    assert.equal(bot.status, 'running')
    const items = await call(inbox, undefined, 200, 'GET', auth, {}, standalone)
    assert.equal(items.items.length, (await call(inbox)).items.length)
    const full = await post('/api/admin/backup', { password })
    await migrate(site)
    await call(
      '/api/admin/restore-platform',
      form({ password, backup: new Blob([full]) }),
      200,
      'POST',
      await session(site),
      {},
      site,
    )
    const login = await session(site)
    assert.equal((await call('/api/admin/users', undefined, 200, 'GET', login, {}, site)).length, 2)
    assert.equal((await call('/api/bots', undefined, 200, 'GET', login, {}, site)).length, 1)
  } finally {
    await Promise.all([site.dispose(), standalone.dispose()])
  }
})
for (const [n, method] of [
  'math',
  'button',
  'emoji',
  'sticker',
  'qa',
  'slider',
  'turnstile',
  'tguard',
].entries()) {
  test('人机验证 ' + method, async () => {
    const uid = 200 + n
    if (method === 'tguard')
      await put(base + '/general', { tguard_api_url: 'https://guard.example.org', tguard_api_key: 'testing' })
    await put(base + '/captcha', { methods: [method], qa: [{ question: '1+3', answers: ['4'] }] })
    await incoming(uid, 'hello')
    const task = calls.at(-1)
    assert.equal(task.chat_id, uid)
    const row = await db.prepare('SELECT * FROM challenges WHERE uid=?').bind(uid).first()
    const data = JSON.parse(row.data)
    assert.equal((await call(inbox + '/messages?uid=' + uid)).items.length, 0)
    if (method === 'slider') {
      const next = message(uid, '第二条')
      await deliver(next)
      await hook({ update_id: ++seq, edited_message: { ...next, text: '修改后的第二条' } })
    }
    assert.equal(data.method, method)
    if (method === 'math' || method === 'qa') await incoming(uid, data.answers[0])
    if (method === 'sticker') await incoming(uid, undefined, { sticker: { file_unique_id: 'star' } })
    if (method === 'button' || method === 'emoji') {
      const buttons = task.reply_markup.inline_keyboard[0]
      const data = buttons.find((item) => method === 'button' || task.text.includes(item.text)).callback_data
      await hook({
        update_id: ++seq,
        callback_query: {
          id: 'query',
          from: { id: uid, first_name: '访客' },
          message: { chat: { id: uid, type: 'private' } },
          data,
        },
      })
    }
    if (method === 'slider' || method === 'turnstile') {
      const link = new URL(task.reply_markup.inline_keyboard[0][0].url)
      const challenge = (challengeToken = link.hash.slice(1))
      const path = '/api/public' + link.pathname
      const state = await post(path, { challenge })
      assert.equal(state.method, method)
      if (method === 'slider') {
        assert.ok(state.image.startsWith('iVBOR'))
        const png = Buffer.from(state.image, 'base64')
        for (let pos = 8; pos < png.length;) {
          const finish = pos + 8 + png.readUInt32BE(pos)
          assert.equal(crc32(png.subarray(pos + 4, finish)), png.readUInt32BE(finish))
          if (png.toString('ascii', pos + 4, pos + 8) === 'IDAT')
            assert.equal(inflateSync(png.subarray(pos + 8, finish)).length, 321 * 96)
          pos = finish + 4
        }
        await post(path, { challenge, answer: '0' }, 422)
      }
      const answer = method === 'slider' ? String(data.target) : 'token'
      await post(path, { challenge, answer })
      await post(path, { challenge, answer }, 410)
    }
    if (method === 'tguard') await incoming(uid, '/start ticket')
    assert.ok(
      (await db.prepare('SELECT verified_at FROM visitors WHERE uid=?').bind(uid).first()).verified_at,
    )
    const replay = (await call(inbox + '/messages?uid=' + uid)).items.map((e) => e.body)
    assert.deepEqual(replay, method === 'slider' ? ['修改后的第二条', 'hello'] : ['hello'])
    await incoming(uid, '已通过')
    assert.equal((await call(inbox + '/messages?uid=' + uid)).items[0].body, '已通过')
  })
}
test('切换话题群、候选群、群回复、模板、编辑、权限与反应', async () => {
  await put(base + '/captcha', { methods: [] })
  const chat = { id: -123456, type: 'supergroup', title: '群', is_forum: true }
  await hook({
    update_id: ++seq,
    my_chat_member: {
      chat,
      new_chat_member: { status: 'administrator', can_manage_topics: true, can_delete_messages: true },
    },
  })
  assert.equal((await call(base + '/candidate-groups'))[0].chat_id, chat.id)
  await put(base, { group_id: chat.id })
  assert.equal((await post(base + '/check')).checks.webhook, true)
  await incoming(981, '/help', { chat })
  assert.ok(calls.at(-1).reply_markup.inline_keyboard.length > 5)
  await hook({
    update_id: ++seq,
    callback_query: { id: 'menu', from: { id: 981 }, message: { chat }, data: 'bf:input:sticker' },
  })
  await incoming(981, undefined, { chat, sticker: { file_id: 'sample', file_unique_id: 'sample-id' } })
  assert.equal((await call(base + '/captcha')).sticker.file_unique_id, 'sample-id')
  await post(inbox + '/reply/12', { scope: 0, text: '旧会话' }, 409)
  const incomingMsg = message(12, '群消息')
  await deliver(incomingMsg)
  assert.equal(calls.at(-1).method, 'copyMessage')
  const thread = calls.at(-1).message_thread_id
  assert.ok(thread)
  const group = (text) => message(981, text, { chat, message_thread_id: thread })
  const reply = group('收到')
  const waiting = await call(inbox + '/sync?scope=' + chat.id)
  await deliver(reply)
  assert.equal(calls.at(-1).chat_id, 12)
  const answered = await call(inbox + '/sync?pending=true&scope=' + chat.id + '&since=' + waiting.version)
  assert.equal(answered.pending, waiting.pending - 1)
  assert.equal(answered.pending, (await call(base + '/stats')).pending)
  assert.deepEqual(answered.page.items.slice(0, 2).map(r => r.body), ['收到', '群消息'])
  await hook({ update_id: ++seq, edited_message: { ...reply, text: '更正' } })
  assert.equal(calls.at(-1).method, 'editMessageText')
  await hook({
    update_id: ++seq,
    message_reaction: { chat, message_id: reply.message_id, new_reaction: [{ type: 'emoji', emoji: '👍' }] },
  })
  assert.equal(calls.at(-1).method, 'setMessageReaction')
  await deliver(group('/r 1'))
  assert.equal(calls.at(-1).text, '常用回复')
  await deliver(group('/setnote 话题备注'))
  assert.equal((await call(base + '/visitors')).items[0].note, '话题备注')
  await deliver(group('/disallow link'))
  assert.equal((await call(base + '/visitors/12/permissions')).link, 'deny')
  await deliver(group('/ban'))
  assert.equal((await call(base + '/visitors')).items[0].banned, 1)
  await deliver(group('/unban'))
  await deliver(group('/verify true'))
  assert.equal((await call(base + '/visitors')).items[0].verified, 1)
  await deliver(group('/verify false'))
  assert.equal((await call(base + '/visitors')).items[0].verified, 0)
  await deliver(group('/terminate'))
  assert.equal(calls.at(-1).reply_markup.inline_keyboard[0][0].callback_data, 'terminate:' + thread)
  await incoming(13, 'spam')
  const held = (await call(inbox + '/messages?kind=hold')).items[0]
  fail = true
  try {
    await post(
      inbox + '/review/' + held.id,
      { scope: chat.id, action: 'release', revision: held.revision },
      403,
    )
  } finally {
    fail = false
  }
  assert.equal((await call(inbox + '/messages?kind=hold')).items[0].id, held.id)
  const count = calls.length
  await post(base + '/reset-spam-topic', {}, 410)
  assert.equal(calls.length, count)
  await put(base, { panel_only: true })
  assert.ok((await call(inbox)).items.some((i) => i.uid === 13))
})
test('访客专属话题内普通及匿名管理员可封禁，封禁后的消息不会转发', async () => {
  const chat = { id: -123456, type: 'supergroup', is_forum: true }
  await put(base, { group_id: chat.id })
  try {
    await incoming(917, '开始会话')
    const topic = { chat, message_thread_id: calls.at(-1).message_thread_id, is_topic_message: true }
    const anonymous = { ...topic, sender_chat: chat, from: { id: 1087968824, is_bot: true } }
    for (const sender of [topic, anonymous]) {
      const index = calls.length
      await incoming(981, '/ban', sender)
      assert.ok(calls.slice(index).some(c =>
        c.method === 'sendMessage' && c.chat_id === chat.id &&
        c.message_thread_id === topic.message_thread_id && c.text.includes('已封禁')
      ), sender === anonymous ? '匿名管理员未收到回执' : '管理员未收到回执')
      const before = calls.length
      await incoming(917, '封禁后的消息')
      assert.equal(calls.slice(before).some(c => c.chat_id === chat.id), false)
      await incoming(981, '/unban', sender)
      assert.match(calls.at(-1).text, /已解除封禁/)
    }
  } finally {
    await put(base, { panel_only: true })
  }
})

test('广告只进拦截箱，放行后才向访客话题投递一次', async () => {
  const group = -123456
  await put(base, { group_id: group })
  try {
    const start = calls.length
    await incoming(914, 'spam')
    const held = (await call(inbox + '/messages?kind=hold&uid=914')).items[0]
    assert.equal(held.origin, 'hold')
    assert.deepEqual(calls.slice(start).filter(c => c.chat_id === group), [])
    const release = { scope: group, action: 'release', revision: held.revision }
    await post(inbox + '/review/' + held.id, release)
    await post(inbox + '/review/' + held.id, release, 409)
    const sent = calls.slice(start).filter(c => c.chat_id === group && c.method === 'copyMessage')
    assert.equal(sent.length, 1)
    assert.ok(sent[0].message_thread_id)
  } finally {
    await put(base, { panel_only: true })
  }
})

test('已有话题的访客触发 AI 评分拦截后不向群里发送文字或媒体', async () => {
  const group = -123456
  await put(base, { group_id: group })
  await incoming(918, '已有会话')
  const state = await call(base + '/ai')
  const saved = await put(base + '/ai', {
    config: { ...state.config, moderation: true, threshold: 5 },
    revision: state.revision, api_key: 'test-only',
  })
  try {
    const start = calls.length
    await incoming(918, undefined, { caption: '广告图片', photo: [{ file_id: 'photo' }] })
    const held = (await call(inbox + '/messages?kind=hold&uid=918')).items[0]
    assert.match(held.reason, /AI 广告评分/)
    assert.deepEqual(calls.slice(start).filter(c => c.chat_id === group), [])
  } finally {
    await put(base + '/ai', { config: state.config, revision: saved.revision, clear_key: true })
    await put(base, { panel_only: true })
  }
})

test('本地先判广告和正常消息，只有不确定时才调用 AI 审核，翻译独立', async () => {
  const state = await call(base + '/ai')
  const desk = await call(inbox + '/settings')
  const config = { ...state.config, moderation: true, threshold: 5, translation: false }
  let saved = await put(base + '/ai', { config, revision: state.revision, api_key: 'test-only' })
  const count = aiRequests.length
  const held = async uid => (await call(inbox + '/messages?kind=hold&uid=' + uid)).items[0]
  const received = async uid => (await call(inbox + '/messages?uid=' + uid)).items[0]
  try {
    await put(inbox + '/settings', {
      normalize: true, first_link: true, observe_minutes: 5, local_ml: true, ml_threshold: 95,
    })
    for (const [uid, text, reason] of [
      [920, 'Ｓ p a m', '关键词 · spam'],
      [921, 'https://example.org', '首条外链'],
      [922, '@someone', '新访客观察期'],
      [923, '免费领取红包点击链接加群', '本地分类'],
    ]) {
      await incoming(uid, text)
      assert.equal((await held(uid)).reason, reason)
    }
    assert.equal(aiRequests.length, count)
    const normal = message(924, '麻烦帮我查询订单')
    await deliver(normal)
    assert.equal(aiRequests.length, count, '高置信正常消息不应调用 AI')
    assert.equal((await received(924)).origin, 'in')

    await hook({ update_id: ++seq, edited_message: { ...normal, text: '未知' } })
    assert.equal(aiRequests.length, count + 1)
    assert.match(aiRequests.at(-1), /Set score/)
    assert.match((await held(924)).reason, /AI 广告评分/)
    await incoming(925, '麻烦帮我查询订单 星空山川银河极光')
    assert.equal(aiRequests.length, count + 2, '大量未知内容不能凭正常前缀直接放行')

    saved = await put(base + '/ai', { config: { ...config, translation: true }, revision: saved.revision })
    await incoming(926, '免费领取红包点击链接加群')
    assert.equal(aiRequests.length, count + 2, '本地已拦截不翻译')
    await incoming(927, 'where is my order')
    assert.equal(aiRequests.length, count + 3)
    assert.doesNotMatch(aiRequests.at(-1), /Set score/)
    assert.match(aiRequests.at(-1), /Set translation/)
    assert.equal((await received(927)).translation, '你好')
    await incoming(928, 'xyz')
    assert.equal(aiRequests.length, count + 4)
    assert.match(aiRequests.at(-1), /Set score/)
    assert.match(aiRequests.at(-1), /Set translation/)
    assert.match((await held(928)).reason, /AI 广告评分/)
    await put(inbox + '/settings', { first_link: false, observe_minutes: 0 })
    await incoming(930, '麻烦帮我查询订单', {
      entities: [{ type: 'text_link', offset: 0, length: 2, url: 'https://example.org' }],
    })
    assert.equal(aiRequests.length, count + 5)
    assert.match(aiRequests.at(-1), /Set score/)
    await put(inbox + '/settings', { local_ml: false })
    await incoming(929, '麻烦帮我查询订单')
    assert.equal(aiRequests.length, count + 6)
    assert.match(aiRequests.at(-1), /Set score/)
  } finally {
    await put(inbox + '/settings', desk)
    await put(base + '/ai', { config: state.config, revision: saved.revision, clear_key: true })
  }
})

test('群内封禁支持指定 ID、引用与匿名管理员，缺少目标时提示且不误封', async () => {
  const chat = { id: -123456, type: 'supergroup', is_forum: true }
  const command = (text, extra) => incoming(981, text, { chat, ...extra })
  const banned = async uid => (await db.prepare(
    'SELECT banned FROM visitors WHERE bot=123456 AND scope=? AND uid=?',
  ).bind(chat.id, uid).first()).banned
  await put(base, { group_id: chat.id })
  try {
    await incoming(915, '正常消息')
    const thread = calls.at(-1).message_thread_id
    const ref = { message_id: 1000 + calls.length, chat }
    await incoming(916, 'spam')
    await command('/ban', { message_thread_id: 98765 })
    assert.match(calls.at(-1).text, /访客 ID/)
    await command('/ban@support123456_bot 916 ', { message_thread_id: 98765 })
    assert.equal(await banned(916), 1)
    assert.equal(await banned(915), 0)
    const before = calls.length
    await incoming(916, '封禁后不应转发')
    assert.equal(calls.slice(before).some(c => c.chat_id === chat.id), false)
    await command('/unban 916', { message_thread_id: 1 })
    assert.equal(await banned(916), 0)
    await command('/ban', { reply_to_message: ref })
    assert.equal(await banned(915), 1)
    const anon = { sender_chat: chat, from: { id: 1087968824, is_bot: true }, message_thread_id: thread }
    await command('/unban', anon)
    assert.equal(await banned(915), 0)
    await command('/ban', { ...anon, sender_chat: { id: -990, type: 'channel' } })
    await command('/ban', { from: { id: 982 }, message_thread_id: thread })
    assert.match(calls.at(-1).text, /仅群主或群管理员/)
    await command('/ban', { from: { id: 983 }, message_thread_id: thread })
    assert.match(calls.at(-1).text, /无法核实管理员身份/)
    await command('/ban 916', { message_thread_id: thread })
    assert.match(calls.at(-1).text, /不一致/)
    assert.equal(await banned(916), 0)
    await command('/ban@another_bot', { message_thread_id: thread })
    await command('/ban abc', { message_thread_id: thread })
    assert.equal(await banned(915), 0)
    await command('/ban', anon)
    assert.equal(await banned(915), 1)
    await command('/unban', { message_thread_id: thread })
    assert.equal(await banned(915), 0)
  } finally {
    await put(base, { panel_only: true })
  }
})

test('话题命令、拦截编辑后放行与撤回沿用同一条映射', async () => {
  const group = -123456
  await put(base, { group_id: group })
  assert.ok(
    calls.some(
      (c) =>
        c.method === 'setMyCommands' &&
        c.scope.chat_id === group &&
        c.commands.some((item) => item.command === 'r'),
    ),
  )
  const msg = message(913, '正常内容')
  await deliver(msg)
  const original = 1000 + calls.length
  const change = (text) => hook({ update_id: ++seq, edited_message: { ...msg, text } })
  const beforeEdit = calls.length
  await change('spam01')
  assert.deepEqual(calls.slice(beforeEdit).filter(c => c.chat_id === group), [])
  const held = (await call(inbox + '/messages?kind=hold&uid=913')).items[0]
  await post(inbox + '/review/' + held.id, { scope: group, action: 'release', revision: held.revision })
  assert.equal(calls.at(-1).method, 'editMessageText')
  assert.equal(calls.at(-1).message_id, original)
  await change('spam02')
  await change('再次修改')
  assert.equal((await call(inbox + '/messages?kind=hold&uid=913')).items.length, 0)
  const rows = (await call(inbox + '/messages?uid=913')).items
  assert.equal(rows.length, 1)
  assert.equal(rows[0].body, '再次修改')
  await incoming(913, '/delete', { reply_to_message: msg })
  assert.equal(calls.at(-3).reply_parameters.message_id, original)
  assert.equal(calls.at(-2).message_id, msg.message_id)
  await put(base, { panel_only: true })
})
test('分批广播、定时续发、重复提交与暂停取消', async () => {
  await db
    .prepare(
      "WITH RECURSIVE x(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM x WHERE n<23) INSERT INTO visitors(bot,scope,uid,tag) SELECT 123456,0,n+5000,'batch' FROM x",
    )
    .run()
  const path = base + '/broadcast'
  const input = { text: '批量通知', tag_filter: 'batch', group_id: 0 }
  async function firstBatch() {
    const job = await post(path, input)
    for (let i = 0; i < 100; i++) {
      const row = await call(path + '/' + job.task_id)
      if (row.status === 'queued' && row.sent === 20) return job.task_id
      await new Promise((r) => setTimeout(r, 20))
    }
    assert.fail('首批广播未完成')
  }
  const job = await firstBatch()
  await post(path, input, 409)
  await (await mf.getWorker()).scheduled({ cron: '* * * * *' })
  const done = await call(path + '/' + job)
  assert.equal(done.sent, 23)
  assert.equal(done.status, 'completed')
  const second = await firstBatch()
  await post(base + '/toggle', { enabled: false })
  const cancelled = await call(path + '/' + second)
  assert.equal(cancelled.status, 'error')
  assert.equal(cancelled.skipped, 3)
  await post(base + '/toggle', { enabled: true })
})
test('跨机器人去重隔离、启动暂停、删除和令牌撤销', async () => {
  const bot = await post('/api/bots', { token: token.replace('123456', '654321'), panel_only: true })
  const path = '/api/bots/' + bot.id
  await call('/webhook/654321', {}, 403, 'POST', '', {
    'X-Telegram-Bot-Api-Secret-Token': hooks.get(123456).secret_token,
  })
  await hook({ update_id: 1, message: message(12, '独立会话') }, 654321)
  await post(path + '/toggle', { enabled: false })
  await incoming(12, '暂停', {}, 654321)
  assert.equal((await call(path + '/inbox/messages')).items.length, 1)
  await post(path + '/toggle', { enabled: true })
  await call(path, undefined, 204, 'DELETE')
  await call(path, undefined, 404)
  await post('/api/auth/logout')
  await call('/api/auth/me', undefined, 401)
  for (let i = 0; i < 8; i++) await post('/api/auth/login', { username: 'admin', password: 'bad' }, 401)
  await post('/api/auth/login', { username: 'admin', password }, 429)
})

function bfb(files) {
  const header = Buffer.concat([Buffer.from('BFB1'), randomBytes(28)])
  const cipher = createCipheriv(
    'aes-256-gcm',
    pbkdf2Sync(password, header.subarray(4, 20), 600000, 32, 'sha256'),
    header.subarray(20),
  )
  cipher.setAAD(header)
  return new Blob([header, cipher.update(zipSync(files)), cipher.final(), cipher.getAuthTag()])
}
test('迁移已读和待回复混合会话，分别删除带空格和不带空格的旧垃圾词', async () => {
  const SQL = await initSqlJs()
  const old = new SQL.Database()
  old.run(`CREATE TABLE settings(key,value);
    CREATE TABLE topics(user_id,thread_id,note);
    CREATE TABLE desk_messages(id,scope,uid,origin,mid,kind,body,created,links,revision,replied_through);
    INSERT INTO desk_messages VALUES(1,0,301,'in',88,'text','已读',1721111111,'[]',1,1),
    (2,0,302,'in',89,'text','待回',1721111234,'[]',1,NULL)`)
  const converted = convertTables(old, {
    meta: { tg_bot_id: 123456, panel_only: true, language: 'zh_CN' },
    words: JSON.stringify({ keywords: ['推广', ' 推广 ', 'x'.repeat(501)] }),
  })
  old.close()
  const instance = new Miniflare(options())
  try {
    await migrate(instance)
    const login = await session(instance)
    const request = (path, body, method = 'GET') => call(path, body, 200, method, login, {}, instance)
    await request('/api/admin/restore-bot',
      form({ token, owner_id: 1, snapshot: new Blob([JSON.stringify(converted)]) }), 'POST')
    const poll = await request(inbox + '/sync?scope=0&pending=true')
    assert.equal(poll.pending, 1)
    assert.deepEqual(poll.contacts.items.map(row => row.uid), [302])
    const words = base + '/spam-keywords'
    const left = await request(words, { keywords: [' 推广 '] }, 'DELETE')
    assert.deepEqual(left, ['推广', 'x'.repeat(501)])
    assert.deepEqual(await request(words, { keywords: left }, 'DELETE'), [])
  } finally {
    await instance.dispose()
  }
})
test('旧版 SQLite、BFB1 单机器人和整站转换后恢复，重新加密令牌', async () => {
  const SQL = await initSqlJs()
  const old = new SQL.Database()
  old.run(`CREATE TABLE settings(key,value);INSERT INTO settings VALUES('time_zone','Asia/Shanghai');
    CREATE TABLE topics(user_id,thread_id,note);INSERT INTO topics VALUES(301,55,'原始备注');
    CREATE TABLE reply_templates(content);INSERT INTO reply_templates VALUES('原模板');
    CREATE TABLE messages(topic_id,in_group,received_id,forwarded_id);
    INSERT INTO messages VALUES(55,0,88,423),(55,1,424,89);
    CREATE TABLE user_stats(user_id,message_count,first_seen,last_seen,language);
    INSERT INTO user_stats VALUES(301,17,1721111111,1721111234,'en');
    CREATE TABLE desk_messages(id,scope,uid,origin,mid,kind,body,created,links,revision);
    INSERT INTO desk_messages VALUES(1,-100,301,'in',88,'text','旧记录',1721111111,'[]',1),
    (2,-100,301,'group',424,'text','原群回复',1721111234,'[]',1)`)
  const bytes = old.export()
  old.close()
  const words = strToU8('{"keywords":["推广"]}')
  const single = bfb({
    'storage.db': bytes,
    'spam_keywords.json': words,
    'manifest.json': strToU8(
      JSON.stringify({ kind: 'bot', tg_bot_id: 123456, group_id: -100, language: 'zh_CN' }),
    ),
  })
  const data = await unpack(single, password)
  const opened = new SQL.Database(data.bytes)
  const converted = convertTables(opened, data)
  opened.close()
  const masterKey = randomBytes(32),
    iv = randomBytes(12)
  const cipher = createCipheriv('aes-256-gcm', masterKey, iv)
  const sealed = Buffer.concat([cipher.update(token), cipher.final(), cipher.getAuthTag()])
  const secret = 'v1:' + iv.toString('base64url') + ':' + sealed.toString('base64url')
  const secondIv = randomBytes(12)
  const secondCipher = createCipheriv('aes-256-gcm', masterKey, secondIv)
  const encrypted = Buffer.concat([secondCipher.update('234567:' + 'B'.repeat(35)), secondCipher.final(), secondCipher.getAuthTag()])
  const secondSecret = 'v1:' + secondIv.toString('base64url') + ':' + encrypted.toString('base64url')
  const second = new SQL.Database(bytes)
  second.run('ALTER TABLE desk_messages ADD COLUMN replied_through INTEGER; DELETE FROM desk_messages WHERE id=2; UPDATE desk_messages SET replied_through=1')
  const catalog = new SQL.Database()
  catalog.run(`CREATE TABLE platform_settings(key,value);CREATE TABLE users(id,role,is_active,username,display_name);
 INSERT INTO users VALUES(1,'admin',1,'admin','站长');
 CREATE TABLE invite_codes(code);CREATE TABLE bot_ai(bot_id,config,revision,encrypted_key);
 INSERT INTO bot_ai VALUES(2,'{"custom":true,"base_url":"https://ai.example.org/v1"}',1,NULL);CREATE TABLE candidate_groups(bot_id);
 CREATE TABLE tenant_bots(id,tg_bot_id,bot_uid,owner_id,tg_bot_username,tg_bot_name,encrypted_token,group_id,language,is_enabled,panel_only);
 INSERT INTO tenant_bots VALUES(1,123456,'publicid',1,'before_bot','测试','${secret}',-100,'zh_CN',1,0);
 INSERT INTO tenant_bots VALUES(2,234567,'secondid',1,'second_bot','第二个','${secondSecret}',-100,'zh_CN',0,0)`)
  const site = bfb({
    'platform.db': catalog.export(),
    'tenants/bot_1/storage.db': bytes,
    'tenants/bot_2/storage.db': second.export(),
    'tenants/bot_1/spam_keywords.json': words,
    'manifest.json': strToU8('{"kind":"platform","version":1}'),
  })
  second.close()
  catalog.close()
  const convertedSite = await convertSite(site, password, masterKey.toString('hex'), { TOKEN_KEY: key })
  for (const platform of [false, true]) {
    const instance = new Miniflare(options())
    try {
      await migrate(instance)
      const auth = await session(instance)
      if (platform)
        await call(
          '/api/admin/restore-platform',
          form({ password, backup: new Blob([convertedSite]) }),
          200,
          'POST',
          auth,
          {},
          instance,
        )
      else
        await call(
          '/api/admin/restore-bot',
          form({ token, owner_id: 1, snapshot: new Blob([JSON.stringify(converted)]) }),
          200,
          'POST',
          auth,
          {},
          instance,
        )
      const login = await session(instance)
      const read = (p) => call(base + p, undefined, 200, 'GET', login, {}, instance)
      assert.equal((await read('/templates'))[0].content, '原模板')
      assert.equal((await read('/inbox')).items[0].body, '原群回复')
      assert.equal((await read('/visitors')).items[0].message_count, 17)
      const db = await instance.getD1Database('DB')
      if (platform) {
        const visitor = await db.prepare('SELECT answered FROM visitors WHERE bot=234567').first()
        assert.equal(visitor.answered, 3)
        const ai = await db.prepare("SELECT data FROM settings WHERE bot=234567 AND name='ai'").first()
        assert.deepEqual(JSON.parse(ai.data), {
          custom: true, config: { base_url: 'https://ai.example.org/v1' }, key: null,
        })
      }
      const ids = await db
        .prepare('SELECT mid,group_mid FROM events WHERE bot=123456 ORDER BY id')
        .raw()
      assert.deepEqual(ids, [
        [88, 423],
        [89, 424],
      ])
      assert.equal((await read('/visitors')).items[0].note, '原始备注')
      assert.deepEqual(await read('/spam-keywords'), ['推广'])
    } finally {
      await instance.dispose()
    }
  }
})
