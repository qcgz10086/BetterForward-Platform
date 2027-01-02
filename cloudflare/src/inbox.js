import { scope, check, int, str, choice, now, notFound, current, conflict } from './common.js'
import { getVisitor, relay, outgoing, updateDelivered } from './relay.js'
import { verifiedSince } from './settings.js'
import { denied } from './filter.js'
import { photo } from './telegram.js'

const fields = `SELECT e.id,e.uid,e.origin,e.kind,e.body,e.translation,e.links,e.created,e.edited,e.reason,e.revision,e.status,
 (e.file_id IS NOT NULL) attached,(e.kind='photo' AND e.file_id IS NOT NULL) photo,
 v.name,v.username,v.nickname,v.bio,v.color,v.note,v.banned,v.banned=0 AND v.incoming>v.answered pending
 `
const join = ' ON v.bot=e.bot AND v.scope=e.scope AND v.uid=e.uid '

// 缓存仅保存日期边界和汇总数字，跨实例的变更由 D1 版本号识别。
const calendars = new Map()
const summaries = new Map()
function remember(cache, key, value) {
  if (cache.size >= 64) cache.delete(cache.keys().next().value)
  cache.set(key, value)
  return value
}
function calendar(timeZone) {
  const cached = calendars.get(timeZone)
  const clock = now()
  if (cached && cached.starts[13] <= clock && clock < cached.tomorrow) return cached
  const fmt = new Intl.DateTimeFormat('sv-SE', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    timeZone,
  })
  const today = Date.parse(fmt.format(clock * 1000) + 'T00:00:00Z')
  const days = Array.from({ length: 15 }, (_, i) =>
    new Date(today - (13 - i) * 86400000).toISOString().slice(0, 10),
  )
  // 先按昨日偏移量推算，遇到夏令时切换再搜索实际日界线。
  const starts = []
  for (const day of days) {
    const guess = starts.length ? starts.at(-1) + 86400 : Date.parse(day + 'T00:00:00Z') / 1000
    if (fmt.format(guess * 1000) === day && fmt.format((guess - 1) * 1000) < day) {
      starts.push(guess)
      continue
    }
    let left = guess - 86400,
      right = guess + 86400
    while (left < right) {
      const mid = Math.floor((left + right) / 2)
      if (fmt.format(mid * 1000) < day) left = mid + 1
      else right = mid
    }
    starts.push(left)
  }
  const tomorrow = starts.pop()
  days.pop()
  return remember(calendars, timeZone, { days, starts, tomorrow })
}
const dayCase = Array.from({ length: 14 }, (_, i) => 'WHEN slot>=? THEN ' + (13 - i)).join(' ')
async function state(c) {
  return (
    (await c.db.one(
      'SELECT version,holds,pending FROM inbox_state WHERE bot=? AND scope=?',
      c.bot.id,
      scope(c.bot),
    )) ?? { version: 'empty', holds: 0, pending: 0 }
  )
}
export async function stats(c) {
  const {
    bot,
    db,
    config: { general, desk, ai, captcha },
  } = c
  const key = [bot.id, scope(bot)]
  const { starts, days } = calendar(general.time_zone)
  const { version } = await state(c)
  const cacheKey = [bot.uid, ...key, general.time_zone, starts[13], captcha.captcha_verification_days].join(
    ':',
  )
  let cached = summaries.get(cacheKey)
  if (!cached || cached.version !== version || cached.expires <= now()) {
    const [summary, rows] = await db.batch([
      db.prepare(
        `SELECT count(*) users,count(*) FILTER(WHERE banned) banned_users,count(*) FILTER(WHERE verified_at>=?) verified_users,
        count(*) FILTER(WHERE banned=0 AND incoming>answered) pending,count(*) FILTER(WHERE last_seen>=?) active_users_today,
        count(*) FILTER(WHERE first_seen>=?) new_users_today FROM visitors WHERE bot=? AND scope=?`,
        verifiedSince(c),
        starts[13],
        starts[13],
        ...key,
      ),
      db.prepare(
        `SELECT CASE ${dayCase} END AS n,sum(incoming) incoming,sum(blocked) blocked,sum(outgoing) outgoing
        FROM traffic WHERE bot=? AND scope=? AND slot>=? GROUP BY n`,
        ...starts.slice().reverse(),
        ...key,
        starts[0],
      ),
    ])
    const daily = days.map((day) => ({ day, incoming: 0, outgoing: 0, blocked: 0 }))
    for (const { n, ...row } of rows.results) Object.assign(daily[n], row)
    cached = remember(summaries, cacheKey, {
      version,
      expires: now() + 60,
      daily,
      counts: summary.results[0],
    })
  }
  const { daily, counts } = cached
  return {
    ...counts,
    daily,
    presence: desk.presence,
    moderation: ai.config.moderation,
    translation: ai.config.translation,
    incoming_today: daily[13].incoming,
    outgoing_today: daily[13].outgoing,
    blocked_today: daily[13].blocked,
  }
}

function queryPage(c, contacts, q) {
  const { db, bot } = c
  const kind = q.get('kind')
  // CROSS JOIN 固定驱动表，让 SQLite 从对应的有序索引直接取一页。
  const alias = contacts ? 'v' : 'e'
  const conditions = [alias + '.bot=?', alias + '.scope=?']
  const params = [bot.id, scope(bot)]
  const limit = contacts ? 40 : 50
  let source, order
  if (contacts) {
    const pending = q.get('pending') === 'true'
    const index = q.get('uid') ? '' : ' INDEXED BY ' + (pending ? 'unanswered' : 'visitor_latest')
    source = ' FROM visitors v' + index + ' CROSS JOIN events e' + join
    order = 'v.latest'
    conditions.push('e.id=v.latest', 'v.latest>0')
    if (pending) conditions.push('v.banned=0 AND v.incoming>v.answered')
  } else {
    const index = q.get('uid')
      ? 'dialog'
      : kind === 'hold'
        ? 'held'
        : kind === 'photos'
          ? 'pictures'
          : kind === 'links'
            ? 'linked'
            : 'feed'
    source = ' FROM events e INDEXED BY ' + index + ' CROSS JOIN visitors v' + join
    order = 'e.id'
    conditions.push(kind === 'hold' ? "e.origin='hold'" : "e.origin!='hold'")
    if (kind === 'links') conditions.push("e.links!='[]'")
    if (kind === 'photos') conditions.push("e.kind='photo' AND e.file_id IS NOT NULL")
    if (q.get('before')) {
      conditions.push('e.id<?')
      params.push(int(Number(q.get('before'))))
    }
  }
  if (q.get('uid')) {
    conditions.push(alias + '.uid=?')
    params.push(int(Number(q.get('uid')), 1))
  }
  if (q.get('q')) {
    const text = contacts
      ? "v.uid||' '||coalesce(v.name,'')||' '||coalesce(v.username,'')||' '||coalesce(v.note,'')||' '||coalesce(v.nickname,'')"
      : "e.body||' '||coalesce(e.translation,'')||' '||e.links"
    conditions.push('instr(lower(' + text + '),lower(?))>0')
    params.push(q.get('q'))
  }
  return db.prepare(
    fields + source + ' WHERE ' + conditions.join(' AND ') + ' ORDER BY ' + order + ' DESC LIMIT ? OFFSET ?',
    ...params,
    limit + 1,
    int(Number(q.get('offset'))),
  )
}
function page(c, rows, holds) {
  const limit = holds === undefined ? 50 : 40
  return {
    items: rows.slice(0, limit).map((row) => ({ ...row, links: JSON.parse(row.links) })),
    more: rows.length > limit,
    scope: scope(c.bot),
    holds,
  }
}
async function list(c, contacts) {
  const rows = await queryPage(c, contacts, c.url.searchParams).all()
  return page(c, rows.results, contacts ? (await state(c)).holds : undefined)
}
async function sync(c) {
  const q = c.url.searchParams
  const group = scope(c.bot)
  check(Number(q.get('scope')) === group, '收件方式已更改，请刷新页面', 409)
  // 先读版本，期间的并发更新最迟在下次轮询时可见。
  const { version, holds, pending } = await state(c)
  if (q.get('since') === version) return { version, unchanged: true }
  const contacts = new URLSearchParams({
    pending: q.get('pending') || '',
    q: q.get('filter') || '',
    offset: q.get('offset') || '0',
  })
  const messages = new URLSearchParams(q)
  messages.delete('offset')
  const [people, events] = await c.db.batch([queryPage(c, true, contacts), queryPage(c, false, messages)])
  return { version, pending, contacts: page(c, people.results, holds), page: page(c, events.results) }
}

export async function inbox(c, action, id) {
  const { bot, method, body: b, db } = c
  const args = [bot.id, scope(bot)]
  if (method === 'GET') {
    if (action === 'sync') return sync(c)
    if (!action || action === 'messages') return list(c, !action)
    if (action === 'photos') {
      const row = await db.one(
        'SELECT file_id,kind FROM events WHERE bot=? AND scope=? AND id=?',
        ...args,
        id,
      )
      if (!row?.file_id) notFound()
      return photo(c, row.file_id, row.kind)
    }
    notFound()
  }
  check(method === 'POST')
  if (action === 'read-all') {
    check(b.scope === scope(bot), '收件方式已更改，请刷新页面', 409)
    const [, count] = await db.batch([
      db.prepare(
        `UPDATE visitors SET answered=incoming WHERE bot=? AND scope=? AND banned=0 AND incoming>answered
         AND EXISTS (SELECT 1 FROM bots WHERE id=? AND coalesce(group_id,0)=?)`,
        ...args, ...args,
      ),
      // 只统计访客行，排除触发器对侧栏计数的更新。
      db.prepare('SELECT changes() AS marked'),
    ])
    return count.results[0]
  }
  current(bot, Number(b.scope))
  if (action === 'review') {
    const row = await db.one(
      "SELECT * FROM events WHERE bot=? AND scope=? AND id=? AND revision=? AND origin IN ('hold','in')",
      ...args,
      id,
      b.revision,
    )
    if (!row) conflict()
    choice(b.action, ['release', 'spam', 'ham'])
    if (b.action === 'release') {
      const v = await getVisitor(c, row.uid)
      check(
        row.origin === 'hold' && v && !v.banned && !denied(c, v, { ...row, links: JSON.parse(row.links) }),
        '该消息无法放行',
        409,
      )
      const claimed = await db.one(
        'UPDATE events SET revision=revision+1 WHERE id=? AND revision=? RETURNING *',
        row.id,
        b.revision,
      )
      if (!claimed) conflict()
      if (!(await updateDelivered(c, v, claimed, claimed))) {
        await relay(c, v, { ...claimed, origin: 'in' })
        const changed = await db.one(
          `UPDATE events SET origin='in',reason=NULL WHERE id=? AND revision=? RETURNING id`,
          row.id,
          claimed.revision,
        )
        if (!changed) conflict()
      }
    } else if (row.origin === 'hold') {
      check(b.action === 'spam', '请使用放行')
      if (!(await db.run('DELETE FROM events WHERE id=? AND revision=?', row.id, row.revision)).meta.changes)
        conflict()
    }
    if (row.body)
      await db.batch([
        db.prepare(
          'INSERT OR REPLACE INTO feedback VALUES(?,?,?,?,?)',
          ...args,
          row.id,
          Number(b.action === 'spam'),
          row.body.slice(0, 512),
        ),
        db.prepare(
          'DELETE FROM feedback WHERE bot=? AND scope=? AND event NOT IN (SELECT event FROM feedback WHERE bot=? AND scope=? ORDER BY event DESC LIMIT 200)',
          ...args,
          ...args,
        ),
      ])
    return { ok: true }
  }
  if (!['reply', 'send-photo'].includes(action)) notFound()
  const user = await getVisitor(c, id)
  check(user && user.incoming && !user.banned, '访客已封禁或不存在', 409)
  const through = b.through == null ? user.incoming : int(Number(b.through))
  if (through)
    check(
      await db.one(
        "SELECT id FROM events WHERE bot=? AND scope=? AND uid=? AND id=? AND origin!='hold'",
        ...args,
        id,
        through,
      ),
      '回复目标已改变',
      409,
    )
  const image = action === 'send-photo' ? b.image : null
  if (action === 'send-photo')
    check(
      image instanceof File &&
        image.size > 0 &&
        image.size <= 10485760 &&
        /^image\/(jpeg|png|webp)$/.test(image.type),
      '请选择 10 MiB 以内的 JPG、PNG 或 WebP 图片',
    )
  return outgoing(c, user, { origin: 'panel', text: image ? null : str(b.text), photo: image, through })
}
