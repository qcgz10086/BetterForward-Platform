import { check, current, scope, choice, str, random, json, database } from './common.js'
import { client } from './telegram.js'

export async function broadcast(c, id) {
  const { bot, body: b, db } = c
  if (c.method === 'POST' && !id) {
    current(bot, b.group_id ?? 0)
    const payload = {
      text: str(b.text),
      parse_mode: b.parse_mode ? choice(b.parse_mode, ['HTML', 'Markdown']) : undefined,
      tag: b.tag_filter || null,
    }
    id = random()
    try {
      await db.batch([
        db.prepare(
          'INSERT INTO jobs(task_id,bot,scope,data,total) VALUES(?,?,?,?,0)',
          id,
          bot.id,
          scope(bot),
          json(payload),
        ),
        db.prepare(
          `INSERT INTO targets SELECT ?,uid FROM visitors WHERE bot=? AND scope=? AND banned=0 AND (? IS NULL OR tag=?)`,
          id,
          bot.id,
          scope(bot),
          payload.tag,
          payload.tag,
        ),
        db.prepare(
          'UPDATE jobs SET total=(SELECT count(*) FROM targets WHERE task=?) WHERE task_id=?',
          id,
          id,
        ),
      ])
    } catch (error) {
      if (error.message?.includes('UNIQUE constraint failed')) check(false, '该机器人已有广播任务', 409)
      throw error
    }
    c.ctx.waitUntil(processBatch(c.env, id))
  } else check(c.method === 'GET' && id)
  const row = await db.one(
    'SELECT task_id,status,sent,total,failed,skipped FROM jobs WHERE bot=? AND task_id=?',
    bot.id,
    id,
  )
  check(row, '任务不存在', 404)
  return row
}
export async function processBatch(env, id) {
  const db = database(env)
  const job = await db.one(
    `UPDATE jobs SET lease=unixepoch()+90,status='running' WHERE task_id=?
    AND status IN ('queued','running') AND lease<=unixepoch() RETURNING *`,
    id,
  )
  if (!job) return
  const bot = await db.one(
    'SELECT b.* FROM bots b JOIN accounts a ON b.account=a.id WHERE b.id=? AND a.is_active=1',
    job.bot,
  )
  if (!bot || !bot.enabled || !bot.connected || scope(bot) !== job.scope) {
    await db.run("UPDATE jobs SET status='error' WHERE task_id=?", id)
    return
  }
  const tg = client({ env }, bot)
  const { tag, ...payload } = JSON.parse(job.data)
  for (let i = 0; i < 20; i++) {
    const item = await db.one(
      `SELECT t.uid,v.banned,v.tag FROM targets t LEFT JOIN visitors v ON v.bot=? AND v.scope=? AND v.uid=t.uid WHERE task=? LIMIT 1`,
      job.bot,
      job.scope,
      id,
    )
    if (!item) break
    let result = 'skipped'
    if (item.banned === 0 && (!tag || tag === item.tag)) {
      try {
        await tg('sendMessage', { chat_id: item.uid, ...payload })
        result = 'sent'
      } catch {
        result = 'failed'
      }
    }
    await db.batch([
      db.prepare('DELETE FROM targets WHERE task=? AND uid=?', id, item.uid),
      db.prepare(
        'UPDATE jobs SET ' +
          result +
          '=' +
          result +
          "+1,lease=unixepoch()+90 WHERE task_id=? AND status='running'",
        id,
      ),
    ])
  }
  await db.run(
    `UPDATE jobs SET lease=0,status=CASE WHEN sent+failed+skipped>=total THEN 'completed' ELSE 'queued' END WHERE task_id=? AND status='running'`,
    id,
  )
}
// 按主键分段扫描，保留每段会话的最新消息、待回复的来信和审核所需的原文。
export async function pruneHistory(db, days) {
  if (!/^[1-9]\d{1,3}$/.test(String(days)) || Number(days) < 30 || Number(days) > 3650) return
  const last = (await db.one("SELECT cursor FROM maintenance WHERE name='history'"))?.cursor || 0
  const rows = await db.all('SELECT id,created FROM events WHERE id>? ORDER BY id LIMIT 200', last)
  if (!rows.length && !last) return
  const cutoff = Math.floor(Date.now() / 1000) - Number(days) * 86400
  const expired = rows.filter((r) => r.created < cutoff)
  const stop = expired.length > 20 ? expired[19].id : rows.at(-1)?.id || 0
  const next = rows.length < 200 && expired.length <= 20 ? 0 : stop
  const batch = []
  if (expired.length)
    batch.push(
      db.prepare(
        `DELETE FROM events WHERE id>? AND id<=? AND created<? AND origin!='hold'
    AND EXISTS (SELECT 1 FROM visitors v WHERE v.bot=events.bot AND v.scope=events.scope AND v.uid=events.uid
      AND v.latest!=events.id AND (events.origin!='in' OR events.id<=v.answered))
    AND NOT EXISTS (SELECT 1 FROM events h WHERE h.bot=events.bot AND h.scope=events.scope AND h.uid=events.uid
      AND h.origin='hold' AND h.mid=events.mid)`,
        last,
        stop,
        cutoff,
      ),
    )
  if (next !== last)
    batch.push(db.prepare("INSERT OR REPLACE INTO maintenance(name,cursor) VALUES('history',?)", next))
  if (batch.length) await db.batch(batch)
}
export async function scheduled(event, env) {
  const db = database(env)
  // 已过期的凭据在请求时立即失效，物理清理每 15 分钟执行一次。
  if (Math.floor(event.scheduledTime / 60000) % 15 === 0) {
    await db.batch(
      [
        'DELETE FROM sessions WHERE expires<=unixepoch()',
        'DELETE FROM attempts WHERE expires<=unixepoch()',
        'DELETE FROM challenges WHERE expires<=unixepoch()',
        'DELETE FROM updates WHERE created<unixepoch()-604800',
        'DELETE FROM traffic WHERE slot<unixepoch()-1382400',
      ].map((sql) => db.prepare(sql)),
    )
    await pruneHistory(db, env.HISTORY_DAYS)
  }
  const jobs = await db.all(
    "SELECT task_id FROM jobs INDEXED BY single_broadcast WHERE status IN ('queued','running') AND lease<=unixepoch() ORDER BY rowid LIMIT 5",
  )
  for (const job of jobs) await processBatch(env, job.task_id)
}
