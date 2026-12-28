import { Problem, jsonBody } from './security.js'
import { check, database, notFound, running } from './common.js'
import { admin, authorize, auth } from './accounts.js'
import { describe, manage, saveBot, client } from './telegram.js'
import { load, settings, visitors } from './settings.js'
import { publicRoute } from './verification.js'
import { webhook, visitor } from './relay.js'
import { stats, inbox } from './inbox.js'
import { broadcast, scheduled } from './jobs.js'
import { backup, restore } from './backup.js'

async function route(c) {
  c.replay = (message) => visitor(c, message)
  const { request, db, url, method } = c
  const hook = url.pathname.match(/^\/webhook\/(master|\d+)$/)
  if (hook && method === 'POST') {
    c.body = await jsonBody(request)
    await webhook(c, hook[1])
    return { ok: true }
  }
  if (method !== 'GET') {
    const origin = request.headers.get('Origin')
    check(!origin || origin === url.origin, '请从本站发起请求', 403)
  }
  if (!url.pathname.startsWith('/api/')) notFound()
  const [section, id, action, sub, op, extra] = url.pathname.slice(5).split('/')
  if (extra !== undefined) notFound()
  if (!['auth', 'public'].includes(section)) await authorize(c)
  if (section === 'admin') check(c.user.role === 'admin', '需要管理员权限', 403)
  c.body = {}
  if (request.body && request.headers.get('content-length') !== '0') {
    if (request.headers.get('Content-Type')?.startsWith('multipart/form-data')) {
      check(
        c.user && Number(request.headers.get('content-length')) <= 17 * 1024 * 1024,
        '上传超过 17 MiB',
        413,
      )
      c.body = Object.fromEntries(await request.formData())
    } else c.body = await jsonBody(request)
  }
  if (section === 'auth') return auth(c, id)
  if (section === 'public') {
    c.bot = await db.one(
      'SELECT b.* FROM bots b JOIN accounts a ON a.id=b.account WHERE a.is_active=1 AND b.uid=?',
      action,
    )
    if (!c.bot || !running(c.bot)) notFound()
    c.tg = client(c, c.bot)
    await load(c)
    return publicRoute(c, id)
  }
  if (section === 'admin') {
    if (method === 'POST' && id === 'backup') return backup(c)
    if (method === 'POST' && ['restore-bot', 'restore-platform', 'import-legacy'].includes(id))
      return restore(c, id)
    return admin(c, id, action)
  }
  if (section !== 'bots') notFound()
  if (!id) {
    if (method === 'POST') return describe(await saveBot(c, c.body))
    if (method !== 'GET') notFound()
    const rows = await db.all('SELECT * FROM bots WHERE account=? ORDER BY rowid DESC', c.user.id)
    return Promise.all(
      rows.map(async (bot) => {
        const item = { ...c, bot }
        await load(item, true)
        return { ...describe(bot), stats: await stats(item) }
      }),
    )
  }
  c.bot = await db.one('SELECT * FROM bots WHERE id=? AND account=?', id, c.user.id)
  if (!c.bot) notFound()
  c.tg = client(c, c.bot)
  if (
    !action ||
    ['toggle', 'check', 'candidate-groups', 'pair', 'unlink', 'reset-spam-topic'].includes(action)
  )
    return manage(c, action)
  if (action === 'backup' && method === 'POST') return backup(c)
  if (action === 'broadcast') return broadcast(c, sub)
  if (action === 'inbox' && sub !== 'settings' && method === 'GET') return inbox(c, sub, op)
  await load(c, action === 'stats')
  if (action === 'stats' && method === 'GET') return stats(c)
  if (action === 'inbox' && sub !== 'settings') return inbox(c, sub, op)
  if (action === 'visitors') return visitors(c, sub, op)
  return settings(c, action, sub)
}
export default {
  scheduled,
  async fetch(request, env, ctx) {
    let response
    try {
      check(
        env.DB && env.ADMIN_PASSWORD?.length >= 16 && /^[A-Za-z0-9+/]{43}=$/.test(env.TOKEN_KEY),
        '请配置 D1、ADMIN_PASSWORD 和 TOKEN_KEY',
        503,
      )
      const url = new URL(request.url)
      const result = await route({
        env,
        ctx,
        request,
        url,
        origin: url.origin,
        method: request.method,
        db: database(env),
      })
      response =
        result instanceof Response
          ? result
          : result === undefined
            ? new Response(null, { status: 204 })
            : Response.json(result)
    } catch (error) {
      const duplicate = error.message?.includes('UNIQUE constraint failed')
      const status = error instanceof Problem ? error.status : duplicate ? 409 : 500
      const detail =
        error instanceof Problem
          ? error.message
          : duplicate
            ? '用户名、Telegram 账号或机器人已被使用'
            : '操作失败，请检查 D1 迁移、服务与密钥配置'
      if (status === 500)
        console.error('Worker request failed', error.name, error.stack?.split('\n').slice(1, 4))
      response = Response.json(
        { detail },
        { status, headers: detail === 'INVITE_INVALID' ? { 'X-BetterForward-Error': detail } : {} },
      )
    }
    response.headers.set('Cache-Control', 'private, no-store')
    return response
  },
}
