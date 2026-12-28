import { enc, check, str, int, json, choice } from './common.js'
import { open, seal } from './security.js'
import { saveBot, describe, install } from './telegram.js'

const botTables = [
  'settings',
  'rules',
  'visitors',
  'events',
  'feedback',
  'candidates',
  'updates',
  'spam_topics',
]
const siteTables = ['accounts', 'platform', 'invites', 'bots', ...botTables]
const limit = 14 * 1024 * 1024
async function key(password, header) {
  str(password, 256, 10)
  const raw = await crypto.subtle.importKey('raw', enc.encode(password), 'PBKDF2', false, ['deriveKey'])
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', hash: 'SHA-256', salt: header.slice(4, 20), iterations: 100000 },
    raw,
    { name: 'AES-GCM', length: 256 },
    false,
    ['encrypt', 'decrypt'],
  )
}
const algorithm = (header) => ({ name: 'AES-GCM', iv: header.slice(20), additionalData: header })
export async function backup(c) {
  const { db, bot, body } = c
  const tables = bot ? botTables : siteTables
  const snapshot = { format: 'cf2', kind: bot ? 'bot' : 'platform' }
  if (bot)
    snapshot.meta = {
      id: bot.id,
      language: bot.language,
      group_id: bot.group_id,
      panel_only: bot.panel_only,
      owner: bot.owner,
      spam_thread: bot.spam_thread,
    }
  const results = await db.batch(
    tables.map((table) =>
      db.prepare('SELECT * FROM ' + table + (bot ? ' WHERE bot=?' : ''), ...(bot ? [bot.id] : [])),
    ),
  )
  for (const [i, name] of tables.entries()) snapshot[name] = results[i].results
  if (bot) {
    const row = snapshot.settings.find((s) => s.name === 'ai')
    if (row) {
      const ai = JSON.parse(row.data)
      if (ai.key) ai.key = await open(c.env, { id: 'ai:' + bot.id, token: ai.key })
      row.data = json(ai)
    }
  }
  const bytes = enc.encode(json(snapshot))
  check(bytes.length <= limit, '备份超过 14 MiB，请使用 D1 数据库导出', 413)
  const header = crypto.getRandomValues(new Uint8Array(32))
  header.set(enc.encode('BFC2'))
  const encrypted = await crypto.subtle.encrypt(algorithm(header), await key(body.password, header), bytes)
  const filename = 'betterforward-' + (bot ? 'bot-' + bot.id : 'platform') + '-' + Date.now() + '.bfb'
  return new Response(new Blob([header, encrypted]), {
    headers: {
      'Content-Type': 'application/octet-stream',
      'Content-Disposition': 'attachment; filename="' + filename + '"',
    },
  })
}
async function decode(b) {
  if (b.snapshot instanceof File) {
    check(b.snapshot.size <= limit, '转换后的快照超过 14 MiB')
    const data = JSON.parse(await b.snapshot.text())
    check(data.format === 'legacy' && data.kind === 'bot')
    return data
  }
  check(b.backup instanceof File && b.backup.size <= limit + 48, '请选择 Cloudflare 版备份')
  const bytes = new Uint8Array(await b.backup.arrayBuffer())
  const header = bytes.slice(0, 32)
  check(new TextDecoder().decode(header.slice(0, 4)) === 'BFC2', '未知备份格式')
  try {
    const plain = await crypto.subtle.decrypt(
      algorithm(header),
      await key(b.password, header),
      bytes.slice(32),
    )
    return JSON.parse(new TextDecoder().decode(plain))
  } catch {
    check(false, '密码错误或备份损坏')
  }
}
// 表名来自固定列表，列只取本地数据库实际存在的字段。
async function append(db, items, table, rows) {
  if (!rows.length) return
  const schema = await db.all('PRAGMA table_info(' + table + ')')
  const columns = schema.map((r) => r.name).filter((k) => rows.some((r) => Object.hasOwn(r, k)))
  const sql =
    'INSERT INTO ' +
    table +
    ' (' +
    columns.join(',') +
    ') SELECT ' +
    columns.map((k) => "json_extract(value,'$." + k + "')").join(',') +
    ' FROM json_each(?)'
  for (let i = 0; i < rows.length; i += 100) items.push(db.prepare(sql, json(rows.slice(i, i + 100))))
}
// journal 在写入时重新统计收件数，仅预填旧版没有聊天原文的历史计数。
function prepareVisitors(data) {
  const counts = new Map()
  const key = (r) => [r.bot, r.scope, r.uid].join(':')
  for (const e of data.events) if (e.origin === 'in') counts.set(key(e), (counts.get(key(e)) || 0) + 1)
  for (const v of data.visitors)
    v.message_count = Math.max(0, (v.message_count || 0) - (counts.get(key(v)) || 0))
}
async function restoreSite(c, data) {
  const { db } = c
  check(
    data.kind === 'platform' &&
      data.format === 'cf2' &&
      data.accounts.some((u) => u.role === 'admin' && u.is_active),
  )
  check(
    c.user.id === 1 &&
      !(await db.one(
        'SELECT 1 FROM bots UNION ALL SELECT 1 FROM accounts WHERE id<>1 UNION ALL SELECT 1 FROM invites',
      )),
    '整站恢复需要空白站点',
    409,
  )
  for (const bot of data.bots) {
    const token = await open(c.env, bot).catch(() => null)
    check(token?.startsWith(bot.id + ':'), '请使用原站点的 TOKEN_KEY')
    bot.connected = 0
    bot.hook = null
    bot.pairing = null
    bot.valid_until = null
  }
  const items = [db.prepare('DELETE FROM accounts WHERE id=1'), db.prepare('DELETE FROM platform')]
  prepareVisitors(data)
  for (const table of siteTables) await append(db, items, table, data[table])
  await db.batch(items)
  for (const bot of data.bots) if (bot.enabled) await install(c, bot)
  return { ok: true }
}
export async function restore(c, path) {
  const { body: b, db } = c
  const data = await decode(b)
  if (path === 'restore-platform') return restoreSite(c, data)
  check(data.kind === 'bot' && ['legacy', 'cf2'].includes(data.format))
  const m = data.meta
  if (m.id) check(String(m.id) === b.token?.split(':')[0], '备份与机器人不匹配')
  const bot = await saveBot(
    c,
    {
      token: b.token,
      tg_api_url: b.tg_api_url,
      language: m.language,
      group_id: m.group_id,
      panel_only: !!m.panel_only,
    },
    null,
    int(Number(b.owner_id), 1),
    true,
  )
  try {
    const offset = (await db.one('SELECT coalesce(max(id),0) n FROM events')).n
    const items = []
    prepareVisitors(data)
    for (const table of botTables) {
      const rows = data[table] || []
      for (const r of rows) {
        r.bot = bot.id
        if (table === 'rules') delete r.id
        if (table === 'settings' && r.name === 'ai') {
          const config = JSON.parse(r.data)
          if (config.key) config.key = await seal(c.env, 'ai:' + bot.id, config.key)
          r.data = json(config)
        }
        if (table === 'visitors') {
          for (const k of ['latest', 'incoming', 'answered']) if (r[k]) r[k] += offset
        }
        if (table === 'events') {
          choice(r.origin, ['in', 'panel', 'group', 'template', 'auto', 'hold'])
          r.id = int(r.id, 1) + offset
          if (r.through_id) r.through_id += offset
        }
        if (table === 'feedback') r.event += offset
      }
      await append(db, items, table, rows)
    }
    items.push(
      db.prepare(
        'UPDATE bots SET enabled=1,owner=?,spam_thread=? WHERE id=?',
        m.owner,
        m.spam_thread,
        bot.id,
      ),
    )
    await db.batch(items)
  } catch (e) {
    await db.run('DELETE FROM bots WHERE id=? AND enabled=0', bot.id)
    throw e
  }
  return describe(await install(c, { ...bot, enabled: 1 }))
}
