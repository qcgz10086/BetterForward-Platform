import { check, json, scope, now, keys, defaults, running } from './common.js'
import { content, classify, denied } from './filter.js'
import { challenge } from './verification.js'
import { analyze, load } from './settings.js'
import { client, telegram } from './telegram.js'
import { menu } from './menu.js'
import { matches, webhookSecret } from './security.js'

export const address = (v) => [v.bot, v.scope, v.uid]
export const where = ' WHERE bot=? AND scope=? AND uid=?'
export const getVisitor = (c, uid) => c.db.one('SELECT * FROM visitors' + where, c.bot.id, scope(c.bot), uid)
const send = (c, chat_id, text, other = {}) => c.tg('sendMessage', { chat_id, text, ...other })
const ignore = () => {}
export async function record(c, v, origin, d) {
  return c.db.one(
    `INSERT INTO events(bot,scope,uid,origin,mid,kind,body,translation,links,file_id,reason,through_id,group_mid)
    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING *`,
    ...address(v),
    origin,
    d.mid,
    d.kind || 'text',
    d.body || '',
    d.translation,
    json(d.links || []),
    d.file_id,
    d.reason,
    d.through,
    d.group_mid,
  )
}

async function createThread(c, v) {
  const title = (v.note || v.nickname || v.name || '访客').slice(0, 90) + ' · ' + v.uid
  const thread = (await c.tg('createForumTopic', { chat_id: v.scope, name: title })).message_thread_id
  await c.db.run('UPDATE visitors SET thread=?' + where, thread, ...address(v))
  v.thread = thread
  return thread
}
export async function relay(c, v, event) {
  const { bot, db, tg } = c
  if (event.origin !== 'in' || (!bot.group_id && !bot.owner)) return
  const dest = bot.group_id || bot.owner
  const params = { chat_id: dest, from_chat_id: v.uid, message_id: event.mid }
  if (bot.group_id) {
    params.message_thread_id = v.thread || (await createThread(c, v))
  } else {
    params.reply_markup = {
      inline_keyboard: [
        [
          {
            text: v.name.slice(0, 24) + ' · ' + v.uid,
            url: c.origin + '/bots/' + bot.id + '?tab=inbox&visitor=' + v.uid,
          },
        ],
      ],
    }
  }
  if (event.reply_id) {
    const prev = await mappedMessage(c, v, event.reply_id, false)
    const target = bot.group_id ? prev?.group_mid : prev?.owner === dest ? prev.relay_id : null
    if (target) params.reply_parameters = { message_id: target, allow_sending_without_reply: true }
  }
  const copy = await tg('copyMessage', params)
  await db.run(
    'UPDATE events SET group_mid=?,owner=?,relay_id=?,status=? WHERE id=?',
    bot.group_id ? copy.message_id : null,
    bot.group_id ? null : dest,
    bot.group_id ? null : copy.message_id,
    'sent',
    event.id,
  )
  if (event.translation)
    await syncTranslation(c, dest, copy.message_id, event, event.translation, params.message_thread_id)
}
// 优先使用消息映射的唯一索引，仅在引用译文时查询分段记录。
async function mappedMessage(c, v, id, group) {
  const direct = group ? 'group_mid=?' : "origin IN ('in','panel','template','group','auto') AND mid=?"
  const row = await c.db.one(
    'SELECT mid,group_mid,relay_id,owner FROM events' + where + ' AND ' + direct,
    ...address(v),
    id,
  )
  if (row) return row
  const origin = group ? "origin='in'" : "origin!='in' AND origin!='hold'"
  return c.db.one(
    'SELECT mid,group_mid,relay_id,owner FROM events' +
      where +
      ' AND ' +
      origin +
      ' AND translated_mid IS NOT NULL AND (translated_mid=? OR ? IN (SELECT value FROM json_each(translation_ids)))',
    ...address(v),
    id,
    id,
  )
}
export async function forward(c, v, event) {
  try {
    await relay(c, v, event)
  } catch (e) {
    await c.db.run("UPDATE events SET status='failed' WHERE id=?", event.id)
    if (e.status !== 403 && e.status !== 502) throw e
  }
}
function translationIds(event) {
  return event.translation_ids
    ? JSON.parse(event.translation_ids)
    : event.translated_mid
      ? [event.translated_mid]
      : []
}
async function syncTranslation(c, chat_id, mid, event, text, thread) {
  const ids = translationIds(event)
  const chunks = text?.match(/[\s\S]{1,4096}/gu) || []
  const old = event.translation?.match(/[\s\S]{1,4096}/gu) || []
  let success = true
  try {
    for (const [i, chunk] of chunks.entries()) {
      if (ids[i]) {
        if (old[i] !== chunk) await c.tg('editMessageText', { chat_id, message_id: ids[i], text: chunk })
      } else {
        ids.push(
          (
            await send(c, chat_id, chunk, {
              message_thread_id: thread,
              reply_parameters: { message_id: mid, allow_sending_without_reply: true },
            })
          ).message_id,
        )
      }
    }
    while (ids.length > chunks.length) {
      await c.tg('deleteMessage', { chat_id, message_id: ids.at(-1) })
      ids.pop()
    }
  } catch {
    success = false
  }
  await c.db.run(
    'UPDATE events SET translated_mid=?,translation_ids=? WHERE id=?',
    ids[0],
    json(ids),
    event.id,
  )
  return success
}
async function translateReply(c, v, entry, origin) {
  const cfg = c.config.ai.config
  const target =
    cfg.visitor_language === 'auto' ? (v.lang_at > now() - 2592000 ? v.lang : v.locale) : cfg.visitor_language
  if (cfg.translation && entry.body && target && origin !== 'template') {
    const result = await analyze(c, entry.body, target).catch(() => ({}))
    if (result.translation !== entry.body) entry.translation = result.translation
    if (!result.translation) return '翻译未成功，已发送原文'
  }
  return null
}
export async function outgoing(c, v, data) {
  const { bot, tg } = c
  const { message, text, photo, origin, through } = data
  const entry = message ? content(message) : photo ? { kind: 'photo' } : { body: text }
  let warning = await translateReply(c, v, entry, origin)
  const active = await c.db.one(
    `SELECT 1 FROM bots b JOIN accounts a ON b.account=a.id JOIN visitors v ON v.bot=b.id
    WHERE b.id=? AND v.scope=? AND v.uid=? AND v.banned=0 AND b.enabled=1 AND b.connected=1
    AND coalesce(b.group_id,0)=v.scope AND a.is_active=1 AND b.token=?`,
    ...address(v),
    bot.token,
  )
  check(active, '机器人或访客状态已变更', 409)
  const params = { chat_id: v.uid }
  if (message?.reply_to_message && v.scope) {
    const ref = message.reply_to_message.message_id
    const reply = await mappedMessage(c, v, ref, true)
    if (reply?.mid) params.reply_parameters = { message_id: reply.mid, allow_sending_without_reply: true }
  }
  let sent
  if (photo) {
    const form = new FormData()
    form.set('chat_id', String(v.uid))
    form.set('photo', photo, 'image.jpg')
    sent = await tg('sendPhoto', form)
    entry.file_id = sent.photo.at(-1).file_id
  } else if (message) {
    sent = await tg('copyMessage', {
      ...params,
      from_chat_id: message.chat.id,
      message_id: message.message_id,
    })
  } else {
    sent = await send(c, v.uid, entry.body, params)
  }
  const event = await record(c, v, origin, {
    ...entry,
    mid: sent.message_id,
    group_mid: v.scope ? message?.message_id : null,
    through: through ?? v.incoming,
  })
  if (entry.translation && !(await syncTranslation(c, v.uid, event.mid, event, entry.translation)))
    warning = '原文已发送，译文投递失败'
  if (v.scope && origin === 'panel' && v.thread) {
    const copy = await tg('copyMessage', {
      chat_id: v.scope,
      message_thread_id: v.thread,
      from_chat_id: v.uid,
      message_id: sent.message_id,
    }).catch(ignore)
    if (copy) await c.db.run('UPDATE events SET group_mid=? WHERE id=?', copy.message_id, event.id)
    else warning = '已回复访客，话题同步失败'
  }
  return { ok: true, warning }
}
async function automatic(c, v, text) {
  const { desk, general } = c.config
  const rules = await c.db.all(
    "SELECT data FROM rules WHERE bot=? AND kind='auto-responses' ORDER BY id",
    v.bot,
  )
  if (!rules.length && desk.presence === 'online') return
  const ordered = rules.map((x) => JSON.parse(x.data)).sort((a, b) => Number(a.is_regex) - Number(b.is_regex))
  const clock = ordered.some((r) => r.start_time && r.end_time)
    ? new Intl.DateTimeFormat('en-GB', {
        timeZone: general.time_zone,
        hour: '2-digit',
        minute: '2-digit',
      }).format(new Date())
    : null
  let answer
  for (const r of ordered) {
    const { start_time: a, end_time: b } = r
    if (a && b && !(a <= b ? clock >= a && clock <= b : clock >= a || clock <= b)) continue
    if (r.is_regex ? new RegExp('^(?:' + r.key + ')', 'u').test(text) : r.key === text) {
      answer = r
      break
    }
  }
  if (!answer && desk.presence !== 'online' && v.last_notice + desk.cooldown * 60 <= now()) {
    await c.db.run('UPDATE visitors SET last_notice=unixepoch()' + where, ...address(v))
    answer = { type: 'text', value: desk[desk.presence] }
  }
  if (!answer) return
  const { type, value } = answer
  const sent =
    type === 'text'
      ? await send(c, v.uid, value)
      : await c.tg('send' + type[0].toUpperCase() + type.slice(1), { chat_id: v.uid, [type]: value })
  await record(c, v, 'auto', {
    mid: sent.message_id,
    kind: type,
    body: type === 'text' ? value : '',
    file_id: type === 'text' ? null : value,
  })
  if (v.scope && v.thread)
    await c
      .tg('copyMessage', {
        chat_id: v.scope,
        message_thread_id: v.thread,
        from_chat_id: v.uid,
        message_id: sent.message_id,
      })
      .catch(ignore)
}
export async function visitor(c, m, callback, edited) {
  const {
    db,
    bot,
    config: { permissions, general },
  } = c
  const uid = m.chat.id
  if (!Number.isSafeInteger(uid) || uid !== m.from?.id || m.from.is_bot) return
  if (m.text?.startsWith('/start bf_') && bot.panel_only) {
    const result = await db.run(
      `UPDATE bots SET owner=?,pairing=NULL,valid_until=NULL WHERE id=? AND owner IS NULL
      AND pairing=? AND valid_until>unixepoch()`,
      uid,
      bot.id,
      m.text.slice(10),
    )
    await send(c, uid, result.meta.changes ? '绑定成功，引用收到的访客消息即可回复。' : '绑定链接已失效')
    return
  }
  if (bot.panel_only && bot.owner === uid) {
    const event = await db.one(
      "SELECT * FROM events WHERE bot=? AND scope=0 AND owner=? AND relay_id=? AND origin='in'",
      bot.id,
      uid,
      m.reply_to_message?.message_id,
    )
    if (!event) return send(c, uid, '请引用机器人转来的访客消息回复。')
    const v = await getVisitor(c, event.uid)
    if (!v || v.banned) return send(c, uid, '访客已封禁或不存在')
    return outgoing(c, v, { message: m, origin: 'group', through: event.id }).catch(() =>
      send(c, uid, '未确认送达，请检查收件箱。'),
    )
  }
  const name = [m.from.first_name, m.from.last_name].filter(Boolean).join(' ') || String(uid)
  const tag = m.text?.match(/^\/start ([A-Za-z0-9_-]{1,64})$/)?.[1]
  const updated = await db.one(
    `INSERT INTO visitors(bot,scope,uid,name,username,tag,locale) VALUES(?,?,?,?,?,?,?)
    ON CONFLICT(bot,scope,uid) DO UPDATE SET name=excluded.name,username=excluded.username,tag=coalesce(excluded.tag,tag),locale=coalesce(excluded.locale,locale)
    WHERE name IS NOT excluded.name OR username IS NOT excluded.username
      OR (excluded.tag IS NOT NULL AND tag IS NOT excluded.tag)
      OR (excluded.locale IS NOT NULL AND locale IS NOT excluded.locale)
    RETURNING *`,
    bot.id,
    scope(bot),
    uid,
    name,
    m.from.username,
    tag,
    m.from.language_code,
  )
  const v = updated ?? (await getVisitor(c, uid))
  if (!v) return
  if (v.banned) {
    if (general.blocked_user_reply_enabled === 'enable')
      await send(c, uid, general.blocked_user_reply_message)
    return
  }
  if (bot.group_id && /^\/delete(?:@\w+)?$/.test(m.text)) {
    const prev = await db.one(
      'SELECT * FROM events' + where + " AND origin='in' AND mid=?",
      ...address(v),
      m.reply_to_message?.message_id,
    )
    if (!prev?.group_mid) return send(c, uid, '请引用已转发的本人消息。')
    await send(c, v.scope, '访客已删除这条消息。', {
      message_thread_id: v.thread,
      reply_parameters: { message_id: prev.group_mid, allow_sending_without_reply: true },
    })
    await db.run('UPDATE events SET group_mid=NULL WHERE id=?', prev.id)
    for (const message_id of [prev.mid, m.message_id])
      await c.tg('deleteMessage', { chat_id: uid, message_id }).catch(ignore)
    return
  }
  const tguardReturn =
    tag &&
    c.config.captcha.methods.includes('tguard') &&
    (await db.one(
      "SELECT 1 FROM challenges WHERE bot=? AND scope=? AND uid=? AND kind='verify' AND json_extract(data,'$.ticket')=? AND expires>unixepoch()",
      ...address(v),
      tag,
    ))
  if (!tguardReturn && /^\/(start|help)(@[\w]+)?(\s|$)/.test(m.text)) {
    const desk = c.config.desk
    if (desk.published)
      return send(
        c,
        uid,
        [desk.title || bot.title, desk.introduction, desk.hours].filter(Boolean).join('\n'),
        {
          reply_markup: { inline_keyboard: [[{ text: desk.button, url: c.origin + '/p/' + bot.uid }]] },
        },
      )
    const welcome = {
      zh_CN: '请发送消息，接待人员会尽快回复。',
      en_US: 'Send your message here.',
      ja_JP: 'メッセージを送信してください。',
    }
    return send(c, uid, general.default_message || welcome[bot.language])
  }
  if ((await challenge(c, v, m, callback, edited)) || callback) return
  const data = content(m)
  if (!data.body && data.kind === 'text') return
  const limit = denied(c, v, data)
  if (limit) {
    if (permissions.permission_restricted_reply_enabled === 'enable')
      await send(c, uid, permissions.permission_restricted_reply_message.replaceAll('{permission}', limit))
    return
  }
  data.mid = m.message_id
  data.reason = await classify(c, v, m, data, edited)
  check(
    await db.one(
      `SELECT 1 FROM bots b JOIN accounts a ON a.id=b.account JOIN visitors v ON v.bot=b.id
       WHERE b.id=? AND v.scope=? AND v.uid=? AND v.banned=0 AND coalesce(b.group_id,0)=v.scope
       AND b.enabled=1 AND b.connected=1 AND a.is_active=1 AND b.token=? AND b.owner IS ?`,
      ...address(v),
      bot.token,
      bot.owner,
    ),
    '接待设置已更改',
    409,
  )
  const origin = data.reason ? 'hold' : 'in'
  const prev = await db.one(
    'SELECT * FROM events' + where + " AND origin IN ('in','hold') AND mid=? ORDER BY id DESC",
    ...address(v),
    data.mid,
  )
  if (prev && !edited) return
  if (
    prev &&
    origin === 'in' &&
    (await updateDelivered(c, v, { ...data, links: json(data.links) }, prev.origin === 'hold' ? prev : null))
  )
    return
  if (prev && (prev.origin === origin || prev.origin === 'hold')) {
    const event = await db.one(
      `UPDATE events SET body=?,kind=?,links=?,file_id=?,reason=?,translation=?,revision=revision+1,
      edited=unixepoch(),origin=? WHERE id=? RETURNING *`,
      data.body,
      data.kind,
      json(data.links),
      data.file_id,
      data.reason,
      data.translation,
      origin,
      prev.id,
    )
    if (prev.origin === 'hold' && origin === 'in') await forward(c, v, event)
    return
  }
  const entry = await record(c, v, origin, data)
  if (origin === 'hold') return
  await forward(c, v, { ...entry, reply_id: m.reply_to_message?.message_id })
  await automatic(c, v, data.body).catch(ignore)
}

// 已送达的消息可能在编辑后被拦截。放行时沿用原消息和话题映射。
export async function updateDelivered(c, v, data, held) {
  const prev = await c.db.one(
    'SELECT * FROM events' + where + " AND origin='in' AND mid=?",
    ...address(v),
    data.mid,
  )
  if (!prev) return false
  const dest = v.scope || c.bot.owner
  const mid = v.scope ? prev.group_mid : prev.owner === dest ? prev.relay_id : null
  if (dest && mid) {
    if (data.body !== prev.body || data.file_id !== prev.file_id) await edit(c, dest, mid, data)
    if (data.translation || prev.translated_mid)
      await syncTranslation(c, dest, mid, prev, data.translation, v.thread)
  }
  const statements = [
    c.db.prepare(
      'UPDATE events SET body=?,kind=?,links=?,file_id=?,translation=?,revision=revision+1,edited=unixepoch() WHERE id=? AND revision=?' +
        (held ? ' AND EXISTS(SELECT 1 FROM events WHERE id=? AND revision=?)' : ''),
      data.body,
      data.kind,
      data.links,
      data.file_id,
      data.translation,
      prev.id,
      prev.revision,
      ...(held ? [held.id, held.revision] : []),
    ),
  ]
  if (held)
    statements.push(
      c.db.prepare('DELETE FROM events WHERE id=? AND revision=? AND changes()=1', held.id, held.revision),
    )
  check((await c.db.batch(statements))[0].meta.changes, '消息已变更', 409)
  return true
}
async function edit(c, chat_id, message_id, d) {
  const p = { chat_id, message_id }
  if (d.kind === 'text') return c.tg('editMessageText', { ...p, text: d.body })
  if (['photo', 'video', 'document', 'animation', 'audio'].includes(d.kind))
    return c.tg('editMessageMedia', { ...p, media: { type: d.kind, media: d.file_id, caption: d.body } })
  return c.tg('editMessageCaption', { ...p, caption: d.body })
}
async function moderateVisitor(c, m, cmd, arg, reply) {
  const { bot, db } = c
  const scopeArgs = [bot.id, bot.group_id]
  if (arg && (!/^[1-9]\d*$/.test(arg) || !Number.isSafeInteger(Number(arg))))
    return reply('请填写有效的数字访客 ID，例如 /' + cmd + ' 123456')
  const topic = m.message_thread_id && await db.one(
    'SELECT uid FROM visitors WHERE bot=? AND scope=? AND thread=?',
    ...scopeArgs,
    m.message_thread_id,
  )
  const ref = m.reply_to_message
  const quoted = ref?.message_id && (!ref.chat || ref.chat.id === bot.group_id) && await db.one(
    'SELECT uid FROM events WHERE bot=? AND scope=? AND group_mid=?',
    ...scopeArgs,
    ref.message_id,
  )
  const targets = new Set([Number(arg), topic?.uid, quoted?.uid].filter(Boolean))
  if (targets.size > 1) return reply('话题、引用或指定的访客 ID 不一致，未执行操作。')
  if (!targets.size)
    return reply('无法确定访客。请在访客话题中发送，引用已转发的消息，或使用 /' + cmd + ' 访客 ID。')
  const [uid] = targets
  const args = [...scopeArgs, uid]
  const [updated] = await db.batch([
    db.prepare('UPDATE visitors SET banned=?' + where, Number(cmd === 'ban'), ...args),
    db.prepare('DELETE FROM challenges' + where + " AND kind='verify'", ...args),
  ])
  if (!updated.meta.changes) return reply('当前群未找到该访客，请核对访客 ID。')
  return reply((cmd === 'ban' ? '已封禁' : '已解除封禁') + '访客 ' + uid)
}

async function groupMessage(c, m, edited, callback) {
  const { bot, db, tg } = c
  if (!bot.group_id || m.chat.id !== bot.group_id) return
  const reply = (text) => send(c, bot.group_id, text, { message_thread_id: m.message_thread_id })
  const [, name, addressed, arg = ''] = m.text?.trim().match(/^\/(\w+)(?:@(\w+))?(?:\s+([\s\S]*))?$/) || []
  if (addressed && addressed.toLowerCase() !== bot.username.toLowerCase()) return
  const cmd = name?.toLowerCase()
  const moderation = cmd === 'ban' || cmd === 'unban'
  if (moderation && edited) return
  if (m.sender_chat) {
    // 匿名管理员以当前群身份发言。关联频道和自动转发均无管理权限。
    if (!moderation || m.sender_chat.id !== bot.group_id || m.is_automatic_forward) return
  } else {
    if (m.from?.is_bot || !m.from?.id) return
    let member
    try {
      member = await tg('getChatMember', { chat_id: bot.group_id, user_id: m.from.id })
    } catch (error) {
      if (!moderation) throw error
      return reply('无法核实管理员身份，未执行操作。请检查机器人群权限后重试。')
    }
    if (!['creator', 'administrator'].includes(member.status)) {
      if (moderation) return reply('仅群主或群管理员可以封禁或解除封禁。')
      return
    }
  }
  if (moderation) return moderateVisitor(c, m, cmd, arg, reply)
  if (callback?.data?.startsWith('terminate:')) {
    const thread = Number(callback.data.split(':')[1])
    const row = await db.one(
      'SELECT uid FROM visitors WHERE bot=? AND scope=? AND thread=?',
      bot.id,
      bot.group_id,
      thread,
    )
    if (!row || thread <= 1) return
    await tg('deleteForumTopic', { chat_id: bot.group_id, message_thread_id: thread })
    return db.run(
      'UPDATE visitors SET thread=NULL WHERE bot=? AND scope=? AND thread=?',
      bot.id,
      bot.group_id,
      thread,
    )
  }
  if ((!edited && (await menu(c, m, callback, cmd))) || callback) return
  if (cmd === 'stats') {
    const stats = await db.one(
      'SELECT count(*) users,sum(message_count) messages FROM visitors WHERE bot=? AND scope=?',
      bot.id,
      bot.group_id,
    )
    return reply('访客 ' + stats.users + ' · 消息 ' + (stats.messages || 0))
  }
  const v =
    !m.message_thread_id && cmd === 'terminate' && /^\d+$/.test(arg)
      ? await getVisitor(c, Number(arg))
      : await db.one(
          'SELECT * FROM visitors WHERE bot=? AND scope=? AND thread=?',
          bot.id,
          bot.group_id,
          m.message_thread_id,
        )
  if (!v) return
  const update = (sql, ...params) => db.run('UPDATE visitors SET ' + sql + where, ...params, ...address(v))
  if (edited) {
    const event = await db.one(
      'SELECT * FROM events' + where + " AND group_mid=? AND origin='group'",
      ...address(v),
      m.message_id,
    )
    if (!event) return
    const data = content(m)
    await translateReply(c, v, data, 'group')
    await edit(c, v.uid, event.mid, data)
    if (event.translated_mid || data.translation)
      await syncTranslation(c, v.uid, event.mid, event, data.translation)
    return db.run(
      'UPDATE events SET body=?,kind=?,file_id=?,links=?,translation=?,revision=revision+1,edited=unixepoch() WHERE id=?',
      data.body,
      data.kind,
      data.file_id,
      json(data.links),
      data.translation,
      event.id,
    )
  }
  if (cmd) {
    switch (cmd) {
      case 'verify':
        if (!['true', 'false'].includes(arg)) return reply('/verify true | false')
        await update('verified_at=?', arg === 'true' ? now() : null)
        await db.run('DELETE FROM challenges' + where, ...address(v))
        return reply(arg === 'true' ? '已通过验证' : '已取消验证')
      case 'info':
        return reply(
          v.name +
            ' · ' +
            v.uid +
            '\n' +
            (v.username ? '@' + v.username : '') +
            '\n' +
            (v.note || '') +
            '\n消息 ' +
            v.message_count,
        )
      case 'setnote':
        await update('note=?', arg.slice(0, 2000))
        return reply('备注已更新')
      case 'getnote':
        return reply(v.note || '暂无备注')
      case 'refresh':
        return tg('editForumTopic', {
          chat_id: v.scope,
          message_thread_id: v.thread,
          name: (v.note || v.name).slice(0, 90) + ' · ' + v.uid,
        })
      case 'terminate':
        if (!v.thread || v.thread === 1) return
        return send(c, v.scope, '确认删除这个访客话题及其群内消息？', {
          message_thread_id: v.thread,
          reply_markup: {
            inline_keyboard: [
              [
                { text: '确认删除', callback_data: 'terminate:' + v.thread },
                { text: '取消', callback_data: 'bf:cancel' },
              ],
            ],
          },
        })
      case 'r': {
        const templates = (
          await db.all("SELECT data FROM rules WHERE bot=? AND kind='templates' ORDER BY id", v.bot)
        ).map((r) => JSON.parse(r.data).content)
        if (!templates[Number(arg) - 1])
          return reply(
            templates
              .map((s, i) => i + 1 + '. ' + s.slice(0, 80))
              .join('\n')
              .slice(0, 4096) || '暂无模板',
          )
        return outgoing(c, v, { text: templates[Number(arg) - 1], origin: 'template' })
      }
      case 'delete': {
        const target = m.reply_to_message?.message_id
        const row = await db.one('SELECT * FROM events' + where + ' AND group_mid=?', ...address(v), target)
        if (!row) return reply('请引用需要删除的消息')
        await tg('deleteMessage', { chat_id: v.uid, message_id: row.mid })
        for (const message_id of translationIds(row))
          await tg('deleteMessage', { chat_id: row.origin === 'in' ? v.scope : v.uid, message_id }).catch(
            ignore,
          )
        await db.run('UPDATE events SET group_mid=NULL WHERE id=?', row.id)
        for (const message_id of [target, m.message_id])
          await tg('deleteMessage', { chat_id: v.scope, message_id }).catch(ignore)
        return
      }
      case 'permissions':
      case 'allow':
      case 'disallow':
      case 'resetpermissions': {
        const rules = { ...defaults('inherit'), ...JSON.parse(v.permissions) }
        if (cmd !== 'permissions') {
          const list = arg === 'all' || !arg ? keys : arg.split(/[\s,]+/)
          if (!list.every((k) => keys.includes(k))) return reply(keys.join(' '))
          for (const k of list) rules[k] = cmd === 'allow' ? 'allow' : cmd === 'disallow' ? 'deny' : 'inherit'
          await update('permissions=?', json(rules))
        }
        return reply(
          Object.entries(rules)
            .map(([k, value]) => k + ' · ' + value)
            .join('\n'),
        )
      }
      default:
        return
    }
  }
  if (v.banned || (!m.text && content(m).kind === 'text')) return
  await outgoing(c, v, { message: m, origin: 'group' }).catch(() => reply('回复未确认送达，请检查访客状态。'))
}
async function reaction(c, m) {
  const group = m.chat.id === c.bot.group_id
  if (!group && m.chat.type !== 'private') return
  const event = await c.db.one(
    'SELECT * FROM events WHERE bot=? AND scope=? AND ' +
      (group ? 'group_mid=?' : "uid=? AND origin IN ('in','group','panel','template','auto') AND mid=?"),
    c.bot.id,
    scope(c.bot),
    ...(group ? [m.message_id] : [m.chat.id, m.message_id]),
  )
  if (!event?.group_mid || !event.mid) return
  await c
    .tg('setMessageReaction', {
      chat_id: group ? event.uid : event.scope,
      message_id: group ? event.mid : event.group_mid,
      reaction: (m.new_reaction || m.reactions?.map((r) => r.type) || [])
        .filter((x) => x.type === 'emoji')
        .slice(0, 1),
    })
    .catch(ignore)
}
export async function webhook(c, id) {
  const { env, db, body: u } = c
  const secret = c.request.headers.get('X-Telegram-Bot-Api-Secret-Token')
  check(secret && (await matches(secret, await webhookSecret(env, id))), 'Webhook 校验失败', 403)
  check(Number.isSafeInteger(u.update_id), '更新编号无效', 400)
  if (id === 'master') {
    const m = u.message
    if (!env.MASTER_BOT_TOKEN || m?.chat.type !== 'private') return
    const code = m.text?.match(/^\/start inv_([\w-]+)$/)?.[1]
    const url = c.origin + (code ? '/?invite=' + encodeURIComponent(code) : '')
    return telegram(env.MASTER_BOT_TOKEN, 'sendMessage', {
      chat_id: m.chat.id,
      text: 'BetterForward 控制台',
      reply_markup: { inline_keyboard: [[{ text: '打开控制台', web_app: { url } }]] },
    })
  }
  const bot = (c.bot = await db.one(
    'SELECT b.* FROM bots b JOIN accounts a ON b.account=a.id WHERE b.id=? AND a.is_active=1',
    id,
  ))
  if (!bot) return
  const lock = await db.run('INSERT OR IGNORE INTO updates(bot,update_id) VALUES(?,?)', bot.id, u.update_id)
  if (!lock.meta.changes) return
  c.tg = client(c, bot)
  try {
    if (u.my_chat_member) {
      const { chat, new_chat_member: m } = u.my_chat_member
      if (['group', 'supergroup'].includes(chat.type)) {
        if (['kicked', 'left'].includes(m.status))
          await db.run('DELETE FROM candidates WHERE bot=? AND chat_id=?', bot.id, chat.id)
        else
          await db.run(
            'INSERT OR REPLACE INTO candidates VALUES(?,?,?,?,?,?)',
            bot.id,
            chat.id,
            chat.title,
            Number(!!chat.is_forum),
            Number(!!m.can_manage_topics),
            Number(!!m.can_delete_messages),
          )
      }
      return
    }
    if (!running(bot)) return
    if (u.message_reaction || u.message_reaction_count)
      return await reaction(c, u.message_reaction || u.message_reaction_count)
    const callback = u.callback_query
    const m = callback
      ? {
          chat: callback.message?.chat,
          from: callback.from,
          message_thread_id: callback.message?.message_thread_id,
        }
      : u.message || u.edited_message
    if (!m?.chat) return
    await load(c)
    if (callback) await c.tg('answerCallbackQuery', { callback_query_id: callback.id }).catch(ignore)
    if (m.chat.type === 'private') await visitor(c, m, callback?.data, !!u.edited_message)
    else await groupMessage(c, m, !!u.edited_message, callback)
  } catch (e) {
    if (e.status >= 400 && e.status < 500) return
    await db.run('DELETE FROM updates WHERE bot=? AND update_id=?', bot.id, u.update_id)
    throw e
  }
}
