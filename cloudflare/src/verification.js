import { check, field, choice, str, random, now, notFound, json, scope } from './common.js'
import { verifiedSince } from './settings.js'

const pick = (n) => crypto.getRandomValues(new Uint32Array(1))[0] % n
const word = (n) => [n >>> 24, (n >>> 16) & 255, (n >>> 8) & 255, n & 255]
const crcTable = Uint32Array.from({ length: 256 }, (_, index) => {
  let n = index
  for (let j = 0; j < 8; j++) n = (n >>> 1) ^ (n & 1 ? 0xedb88320 : 0)
  return n
})
function chunk(type, bytes) {
  const data = new Uint8Array(12 + bytes.length)
  data.set(word(bytes.length))
  data.set(new TextEncoder().encode(type), 4)
  data.set(bytes, 8)
  let crc = -1
  for (let i = 4; i < data.length - 4; i++) crc = crcTable[(crc ^ data[i]) & 255] ^ (crc >>> 8)
  data.set(word(~crc), data.length - 4)
  return String.fromCharCode(...data)
}
async function puzzle(target) {
  const buf = crypto.getRandomValues(new Uint8Array(321 * 96))
  for (let y = 0; y < 96; y++) {
    buf[y * 321] = 0
    for (let x = 0; x < 320; x++) {
      const i = y * 321 + x + 1,
        dx = x - target,
        dy = y - 48
      buf[i] =
        ((Math.abs(dx) < 16 && Math.abs(dy) < 16) || dx ** 2 + (dy + 16) ** 2 < 36
          ? 42
          : 170 + (x + y) / 10) +
        (buf[i] % 32)
    }
  }
  const compressed = await new Response(
    new Response(buf).body.pipeThrough(new CompressionStream('deflate')),
  ).arrayBuffer()
  return btoa(
    String.fromCharCode(137, 80, 78, 71, 13, 10, 26, 10) +
      chunk('IHDR', [...word(320), ...word(96), 8, 0, 0, 0, 0]) +
      chunk('IDAT', new Uint8Array(compressed)) +
      chunk('IEND', []),
  )
}
const say = (c, uid, text, buttons) =>
  c.tg('sendMessage', {
    chat_id: uid,
    text,
    reply_markup: buttons ? { inline_keyboard: buttons } : undefined,
  })
const langs = {
  zh_CN: [
    '验证成功。',
    '验证失败，请重试。',
    '点击验证',
    '选择相同的表情',
    '请发送贴纸',
    '请在 5 分钟内完成验证',
    '打开验证页',
    '检查验证',
    '编辑个人主页',
    '待发消息已满，请验证后重发。',
  ],
  en_US: [
    'Verified.',
    'Please try again.',
    'Verify',
    'Match the emoji',
    'Send a sticker',
    'Complete verification in 5 minutes',
    'Verify online',
    'Check verification',
    'Edit profile',
    'Queue full. Resend after verification.',
  ],
  ja_JP: [
    '認証しました。',
    '再試行してください。',
    '認証',
    '同じ絵文字を選択',
    'スタンプを送信',
    '5 分以内に認証してください',
    '認証ページ',
    '確認',
    'プロフィール編集',
    '認証後にもう一度送信してください。',
  ],
}
async function issue(c, uid, kind, data, token) {
  await c.db.run(
    `INSERT OR REPLACE INTO challenges(bot,scope,uid,kind,token,data,expires)
    VALUES(?,?,?,?,?,?,unixepoch()+300)`,
    c.bot.id,
    scope(c.bot),
    uid,
    kind,
    token,
    json(data),
  )
}
async function finish(c, row, passed) {
  if (!passed) {
    const result = await c.db.one(
      'UPDATE challenges SET attempts=attempts+1 WHERE token=? RETURNING attempts',
      row.token,
    )
    check(result && result.attempts < 3, '验证已失效，请重新发送消息', 410)
    return false
  }
  const [changed, removed] = await c.db.batch([
    c.db.prepare(
      `UPDATE visitors SET verified_at=unixepoch() WHERE bot=? AND scope=? AND uid=? AND banned=0
      AND EXISTS (SELECT 1 FROM challenges WHERE token=? AND expires>unixepoch() AND attempts<3)`,
      row.bot,
      row.scope,
      row.uid,
      row.token,
    ),
    c.db.prepare('DELETE FROM challenges WHERE token=? RETURNING data', row.token),
  ])
  check(changed.meta.changes, '验证已失效', 410)
  await say(c, row.uid, langs[c.bot.language][0]).catch(() => {})
  const queued = JSON.parse(removed.results[0].data).queued || []
  for (const message of queued.sort((a, b) => a.message_id - b.message_id)) await c.replay(message)
  return true
}

function enqueue(data, msg) {
  if (!msg.message_id || msg.text?.startsWith('/')) return true
  const queue = (data.queued ??= [])
  const index = queue.findIndex((m) => m.message_id === msg.message_id)
  const copy = {
    ...msg,
    reply_to_message: msg.reply_to_message ? { message_id: msg.reply_to_message.message_id } : undefined,
  }
  if (index >= 0) queue[index] = copy
  else {
    const groups = new Set([...queue, msg].map((m) => m.media_group_id || m.message_id))
    if (queue.length >= 20 || groups.size > 5) return false
    queue.push(copy)
  }
  return true
}
export async function challenge(c, v, msg, callback, edited) {
  const { captcha, general } = c.config
  const { uid } = v
  const text = langs[c.bot.language]
  const token = random()
  const link = (kind) => c.origin + '/' + kind + '/' + c.bot.uid + '#' + token
  if (msg.text === '/profile') {
    if (!v.incoming) {
      await say(
        c,
        uid,
        {
          zh_CN: '请先发送一条普通消息。',
          en_US: 'Please send a message first.',
          ja_JP: '先にメッセージを送ってください。',
        }[c.bot.language],
      )
      return true
    }
    await issue(c, uid, 'visitor', {}, token)
    await say(c, uid, text[8], [[{ text: text[8], url: link('visitor') }]])
    return true
  }
  if (!captcha.methods.length || (v.verified_at != null && v.verified_at >= verifiedSince(c))) return false
  const pending = await c.db.one(
    `SELECT * FROM challenges WHERE bot=? AND scope=? AND uid=? AND kind='verify'
    AND expires>unixepoch() AND attempts<3`,
    v.bot,
    v.scope,
    uid,
  )
  if (pending) {
    const data = JSON.parse(pending.data)
    let passed = false
    if (
      edited ||
      (!callback &&
        ['slider', 'turnstile', 'emoji', 'button', 'tguard'].includes(data.method) &&
        !msg.text?.startsWith('/start '))
    ) {
      const saved = enqueue(data, msg)
      if (saved) await c.db.run('UPDATE challenges SET data=? WHERE token=?', json(data), pending.token)
      if (!edited) await say(c, uid, saved ? text[5] : text[9])
      return true
    }
    if (['slider', 'turnstile'].includes(data.method)) return true
    if (data.method === 'tguard') {
      const response = await fetch(
        general.tguard_api_url + '/api/v1/verification-status/' + encodeURIComponent(data.ticket),
        { redirect: 'manual', signal: AbortSignal.timeout(5000) },
      )
      const status = await response.json()
      passed = response.ok && status.completed === true && !status.expired
    } else if (data.method === 'sticker')
      passed = !!msg.sticker && (!data.target || msg.sticker.file_unique_id === data.target)
    else if (data.method === 'button' || data.method === 'emoji')
      passed = callback === pending.token + ':' + data.target
    else passed = data.answers.includes((msg.text || '').trim().toLowerCase())
    if (
      !(await finish(c, pending, passed).catch((e) => {
        if (e.status === 410) return false
        throw e
      }))
    )
      await say(c, uid, text[1])
    return true
  }
  if (callback) return true
  const method = captcha.methods[pick(captcha.methods.length)]
  const data = { method }
  enqueue(data, msg)
  let prompt = text[5],
    buttons
  if (method === 'math') {
    const a = 1 + pick(10),
      b = 1 + pick(10)
    data.answers = [String(a + b)]
    prompt = a + ' + ' + b + ' = ?'
  } else if (method === 'qa') {
    const q = captcha.qa[pick(captcha.qa.length)]
    data.answers = q.answers.map((a) => a.trim().toLowerCase())
    prompt = q.question
  } else if (method === 'sticker') {
    if (captcha.sticker.mode === 'match') {
      data.target = captcha.sticker.file_unique_id
      await c.tg('sendSticker', { chat_id: uid, sticker: captcha.sticker.file_id })
    }
    prompt = text[4]
  } else if (method === 'button' || method === 'emoji') {
    const options = method === 'button' ? [text[2]] : ['🍎', '🍌', '🌙', '🎈', '🌵', '🐝']
    data.target = pick(options.length)
    prompt = method === 'button' ? text[5] : text[3] + ' ' + options[data.target]
    buttons = [options.map((label, i) => ({ text: label, callback_data: token + ':' + i }))]
  } else if (method === 'tguard') {
    const response = await fetch(general.tguard_api_url + '/api/verification/create', {
      method: 'POST',
      redirect: 'manual',
      headers: { 'X-API-Key': general.tguard_api_key, 'Content-Type': 'application/json' },
      body: json({ user_id: uid, bot_username: c.bot.username }),
      signal: AbortSignal.timeout(10000),
    })
    const result = await response.json()
    check(
      response.ok && result.token && result.verification_url?.startsWith('https://'),
      'TGuard 服务不可用',
      502,
    )
    data.ticket = result.token
    buttons = [
      [{ text: text[6], web_app: { url: result.verification_url } }],
      [{ text: text[7], callback_data: token + ':check' }],
    ]
  } else {
    if (method === 'slider') data.target = 50 + pick(221)
    buttons = [[{ text: text[6], url: link('verify') }]]
  }
  await issue(c, uid, 'verify', data, token)
  try {
    await say(c, uid, prompt, buttons)
  } catch (e) {
    await c.db.run('DELETE FROM challenges WHERE token=?', token)
    throw e
  }
  return true
}
export async function publicRoute(c, action) {
  const {
    bot,
    body: b,
    method,
    db,
    config: { desk },
  } = c
  if (action === 'pages' && method === 'GET' && desk.published)
    return {
      ...field(desk, ['hours', 'introduction', 'color', 'button', 'presence']),
      name: desk.title || bot.title,
      username: bot.username,
    }
  if (method !== 'POST' || !['visitor', 'verify'].includes(action)) notFound()
  const row = await db.one(
    `SELECT t.* FROM challenges t JOIN visitors v USING(bot,scope,uid)
    WHERE t.bot=? AND t.scope=? AND kind=? AND token=? AND expires>unixepoch() AND attempts<3 AND NOT banned`,
    bot.id,
    scope(bot),
    action,
    str(b.challenge, 43, 43),
  )
  check(row, '链接已失效，请在 Telegram 重新申请', 410)
  const args = [bot.id, scope(bot), row.uid]
  if (action === 'visitor') {
    const p = b.profile
    if (p) {
      const [updated] = await db.batch([
        db.prepare(
          `UPDATE visitors SET nickname=?,bio=?,color=? WHERE bot=? AND scope=? AND uid=?
        AND EXISTS(SELECT 1 FROM challenges WHERE token=? AND expires>unixepoch())`,
          str(p.nickname, 40, 0),
          str(p.bio, 250, 0),
          choice(p.color, ['teal', 'rose', 'blue', 'violet']),
          ...args,
          row.token,
        ),
        db.prepare('DELETE FROM challenges WHERE token=?', row.token),
      ])
      check(updated.meta.changes, '链接已失效', 410)
    }
    return db.one(
      "SELECT coalesce(nickname,'') nickname,coalesce(bio,'') bio,color FROM visitors WHERE bot=? AND scope=? AND uid=?",
      ...args,
    )
  }
  const data = JSON.parse(row.data)
  check(['slider', 'turnstile'].includes(data.method))
  const slider = data.method === 'slider'
  if (b.answer === undefined)
    return slider
      ? { method: 'slider', image: await puzzle(data.target) }
      : { method: 'turnstile', sitekey: c.env.TURNSTILE_SITE_KEY }
  let valid
  if (slider) valid = /^\d{1,3}$/.test(b.answer) && Math.abs(Number(b.answer) - data.target) <= 5
  else {
    const response = await fetch('https://challenges.cloudflare.com/turnstile/v0/siteverify', {
      method: 'POST',
      body: new URLSearchParams({ secret: c.env.TURNSTILE_SECRET_KEY, response: str(b.answer, 2048) }),
    })
    const r = await response.json()
    valid =
      r.success === true && r.cdata === row.token && r.action === 'visitor' && r.hostname === c.url.hostname
  }
  check(await finish(c, row, valid), '验证失败，请重试')
  return { ok: true }
}
