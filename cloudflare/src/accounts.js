import { matches, Problem, webhookSecret } from './security.js'
import { check, choice, str, int, random, sha, enc, hex, hmac, now, notFound } from './common.js'
import { telegram, removeBot } from './telegram.js'

const userSQL = `SELECT id, username, display_name, role, max_bots, is_active, tg_user_id,tg_username,
 tg_photo_url,created_at,last_login_at,(SELECT count(*) FROM bots WHERE account=accounts.id) bot_count FROM accounts`
const profile = (db, id) => db.one(userSQL + ' WHERE id=?', id)
async function hash(password, salt = random()) {
  const key = await crypto.subtle.importKey('raw', enc.encode(password), 'PBKDF2', false, ['deriveBits'])
  const value = await crypto.subtle.deriveBits(
    { name: 'PBKDF2', hash: 'SHA-256', iterations: 100000, salt: enc.encode(salt) },
    key,
    256,
  )
  return salt + '.' + hex(new Uint8Array(value))
}
async function verify(env, user, pw) {
  if (typeof pw !== 'string' || pw.length > 256 || !user) return false
  if (!user.password) return user.id === 1 && matches(pw, env.ADMIN_PASSWORD)
  return matches(await hash(pw, user.password.split('.')[0]), user.password)
}
async function rate(c, kind) {
  const { db, request } = c
  const ip = kind + ':' + (request.headers.get('CF-Connecting-IP') || 'local')
  const result = await db.one(
    `INSERT INTO attempts VALUES (?,1,unixepoch()+300)
    ON CONFLICT(ip) DO UPDATE SET count=CASE WHEN expires<=unixepoch() THEN 1 ELSE count+1 END,
    expires=CASE WHEN expires<=unixepoch() THEN unixepoch()+300 ELSE expires END RETURNING count`,
    ip,
  )
  check(result.count <= 8, '操作过于频繁，5 分钟后重试', 429)
  return ip
}
async function login(c, id) {
  const user = await profile(c.db, id)
  check(user?.is_active, '账号已停用', 403)
  const token = random()
  await c.db.batch([
    c.db.prepare('UPDATE accounts SET last_login_at=unixepoch() WHERE id=?', id),
    c.db.prepare(
      'INSERT INTO sessions(digest,account,expires) VALUES (?,?,unixepoch()+43200)',
      hex(await sha(token)),
      id,
    ),
  ])
  return { access_token: token, token_type: 'bearer', user }
}
export async function authorize(c) {
  const token = c.request.headers.get('Authorization')?.match(/^Bearer ([\w-]{43})$/)?.[1]
  check(token, '请登录', 401)
  c.session = hex(await sha(token))
  c.user = await c.db.one(
    `SELECT a.* FROM accounts a JOIN sessions s ON a.id=s.account
    WHERE s.digest=? AND s.expires>unixepoch() AND a.is_active=1`,
    c.session,
  )
  check(c.user, '登录已过期', 401)
}

async function telegramProfile(env, body) {
  const token = env.MASTER_BOT_TOKEN
  check(token, '未设置母机器人', 503)
  const tma = !!body.init_data
  check(tma !== !!body.tg_data)
  const params = tma ? new URLSearchParams(body.init_data) : new URLSearchParams(body.tg_data)
  const supplied = params.get('hash')
  params.delete('hash')
  check(new Set(params.keys()).size === params.size && supplied, '身份信息无效', 401)
  const data = [...params]
    .map(([k, v]) => k + '=' + v)
    .sort()
    .join('\n')
  const key = tma ? await hmac('WebAppData', token) : await sha(token)
  const age = now() - Number(params.get('auth_date'))
  check(
    age >= -30 && age <= 86400 && (await matches(supplied, hex(await hmac(key, data)))),
    'Telegram 签名无效或已过期',
    401,
  )
  const tg = tma ? JSON.parse(params.get('user')) : Object.fromEntries(params)
  return {
    id: int(Number(tg.id), 1),
    username: tg.username || null,
    name: [tg.first_name, tg.last_name].filter(Boolean).join(' ') || String(tg.id),
    photo: tg.photo_url || null,
    invite: params.get('start_param')?.match(/^inv_(.+)$/)?.[1],
  }
}

async function register(c, tg) {
  const { db, body: b } = c
  const { registration_mode: mode } = await db.one('SELECT * FROM platform')
  check(mode !== 'closed', '注册已关闭', 403)
  const code = b.invite_code?.trim() || tg?.invite
  if (mode === 'invite_only') check(code, '需要邀请码', 428)
  const username = tg ? null : str(b.username, 64, 3)
  const password = tg ? null : await hash(strPassword(b.password))
  // 同一事务内检查额度并扣减邀请码，账号冲突时整批回滚。
  const [insert] = await db.batch([
    db.prepare(
      `INSERT INTO accounts(username,password,display_name,tg_user_id,tg_username,tg_photo_url,max_bots)
      SELECT ?,?,?,?,?,?,default_max_bots FROM platform WHERE registration_mode='open' OR
      (registration_mode='invite_only' AND EXISTS(SELECT 1 FROM invites WHERE code=? AND used_count<max_uses
      AND (expires_at IS NULL OR expires_at>unixepoch()))) RETURNING id`,
      username,
      password,
      tg?.name || str(b.display_name || username, 120),
      tg?.id,
      tg?.username,
      tg?.photo,
      code,
    ),
    db.prepare(
      `UPDATE invites SET used_count=used_count+1 WHERE code=? AND changes()=1
      AND (SELECT registration_mode FROM platform)='invite_only'`,
      code,
    ),
  ])
  if (!insert.results.length) throw new Problem(403, 'INVITE_INVALID')
  return login(c, insert.results[0].id)
}
function strPassword(pw) {
  check(typeof pw === 'string' && pw.length >= 8 && pw.length <= 256 && pw.trim(), '密码应为 8 至 256 个字符')
  return pw
}

export async function auth(c, action) {
  const { db, env, body: b, method } = c
  if (method === 'GET' && ['public-config', 'widget-status'].includes(action)) {
    const p = await db.one('SELECT * FROM platform')
    const enabled = !!env.MASTER_BOT_TOKEN && c.origin.startsWith('https://')
    if (action === 'widget-status') {
      if (!enabled || !p.master) return { available: false }
      const endpoint = new URL('https://oauth.telegram.org/embed/' + encodeURIComponent(p.master))
      endpoint.search = new URLSearchParams({
        origin: c.origin,
        return_to: c.origin + '/login',
        size: 'large',
        request_access: 'write',
      })
      const result = await fetch(endpoint, {
        redirect: 'manual',
        signal: AbortSignal.timeout(3000),
        cf: { cacheTtl: 60 },
      }).catch(() => null)
      return { available: !!result?.ok && (await result.text()).toLowerCase().includes('<html') }
    }
    return {
      registration_mode: p.registration_mode,
      master_bot_username: enabled ? p.master : null,
      tg_login_enabled: enabled,
      telegram_https_configured: c.origin.startsWith('https://'),
    }
  }
  if (method === 'POST') {
    if (action === 'login') {
      const ip = await rate(c, 'login')
      const row = await db.one('SELECT * FROM accounts WHERE username=?', str(b.username, 64))
      check(await verify(env, row, b.password), '用户名或密码错误', 401)
      await db.run('DELETE FROM attempts WHERE ip=?', ip)
      return login(c, row.id)
    }
    if (action === 'register') {
      await rate(c, 'register')
      return register(c)
    }
    if (['tma', 'tg-widget'].includes(action)) {
      const tg = await telegramProfile(env, b)
      const row = await db.one(
        'UPDATE accounts SET tg_username=?,tg_photo_url=? WHERE tg_user_id=? RETURNING id',
        tg.username,
        tg.photo,
        tg.id,
      )
      return row ? login(c, row.id) : register(c, tg)
    }
  }
  await authorize(c)
  const u = c.user
  if (method === 'GET' && action === 'me') return profile(db, u.id)
  if (method === 'POST' && action === 'logout') {
    await db.run('DELETE FROM sessions WHERE digest=?', c.session)
    return { ok: true }
  }
  if (method === 'PUT' && action === 'profile') {
    const name = b.username != null ? str(b.username, 64, 3) : u.username
    const display = b.display_name != null ? str(b.display_name, 120) : u.display_name
    let password = u.password
    if (b.new_password) {
      if (u.password || u.id === 1) check(await verify(env, u, b.current_password), '当前密码错误', 403)
      password = await hash(strPassword(b.new_password))
    }
    await db.batch([
      db.prepare(
        'UPDATE accounts SET username=?,display_name=?,password=? WHERE id=?',
        name,
        display,
        password,
        u.id,
      ),
      ...(b.new_password
        ? [db.prepare('DELETE FROM sessions WHERE account=? AND digest!=?', u.id, c.session)]
        : []),
    ])
  } else if (method === 'POST' && action === 'bind-tg') {
    const tg = await telegramProfile(env, b)
    check(!u.tg_user_id || u.tg_user_id === tg.id, '请先解绑原账号', 409)
    await db.run(
      'UPDATE accounts SET tg_user_id=?,tg_username=?,tg_photo_url=? WHERE id=?',
      tg.id,
      tg.username,
      tg.photo,
      u.id,
    )
  } else if (method === 'POST' && action === 'unbind-tg') {
    check(u.username && (await verify(env, u, b.current_password)), '请检查当前密码', 403)
    await db.run('UPDATE accounts SET tg_user_id=NULL,tg_username=NULL,tg_photo_url=NULL WHERE id=?', u.id)
  } else notFound()
  return profile(db, u.id)
}

export async function initMaster(c) {
  const token = c.env.MASTER_BOT_TOKEN
  check(token && c.origin.startsWith('https://'), '请配置母机器人与 HTTPS')
  const me = await telegram(token, 'getMe', {})
  check(!(await c.db.one('SELECT 1 FROM bots WHERE id=?', me.id)), '母机器人已被托管', 409)
  await telegram(token, 'setWebhook', {
    url: c.origin + '/webhook/master',
    secret_token: await webhookSecret(c.env, 'master'),
    allowed_updates: ['message'],
    max_connections: 1,
  })
  await telegram(token, 'setChatMenuButton', {
    menu_button: { type: 'web_app', text: '管理控制台', web_app: { url: c.origin } },
  })
  await c.db.run('UPDATE platform SET master=?', me.username)
  return { username: me.username }
}

export async function admin(c, action, id) {
  const { db, user, method, body: b, url } = c
  const q = url.searchParams
  const get = method === 'GET',
    post = method === 'POST'
  if (action === 'master' && post) return initMaster(c)
  if (action === 'version' && get) {
    const current = '1.0.0-cf.3'
    const resp = await fetch('https://api.github.com/repos/qcgz10086/BetterForward-Platform/commits/main', {
      headers: { 'User-Agent': 'BetterForward' },
      signal: AbortSignal.timeout(5000),
    }).catch(() => null)
    const latest = resp?.ok ? (await resp.json()).sha : ''
    return { current, branch: 'main', latest, same: latest ? latest.startsWith('5a7883a') : null }
  }
  if (action === 'overview' && get) {
    const data = await db.one(`SELECT (SELECT count(*) FROM accounts) users,count(*) bots,
      count(*) FILTER(WHERE enabled AND connected AND (panel_only OR group_id IS NOT NULL)) running_bots,
      count(failure) error_bots,(SELECT count(*) FROM targets) pending,
      (SELECT count(*) FROM jobs WHERE status='running') processing FROM bots`)
    return {
      ...data,
      queue: {
        main_queue_size: data.pending,
        processing_users_count: data.processing,
        workers_count: data.processing,
      },
    }
  }
  if (action === 'settings') {
    if (method === 'PUT') {
      const mode = choice(b.registration_mode, ['invite_only', 'open', 'closed'])
      await db.run(
        'UPDATE platform SET registration_mode=?,default_max_bots=?',
        mode,
        int(b.default_max_bots, 1, 100),
      )
    } else check(get)
    return db.one('SELECT registration_mode,default_max_bots FROM platform')
  }
  if (action === 'invites') {
    const { master } = await db.one('SELECT master FROM platform')
    if (method === 'DELETE' && id) return void (await db.run('DELETE FROM invites WHERE code=?', id))
    let rows
    if (post) {
      const count = int(b.count ?? 1, 1, 100)
      if (b.expires_at != null) int(b.expires_at, now() + 1)
      rows = (
        await db.batch(
          Array.from({ length: count }, () =>
            db.prepare(
              `INSERT INTO invites(code,note,max_uses,expires_at,created_by)
        VALUES(?,?,?,?,?) RETURNING *`,
              'INV-' + random().slice(0, 14),
              str(b.note || '', 300, 0),
              int(b.max_uses ?? 1, 1, 10000),
              b.expires_at,
              user.id,
            ),
          ),
        )
      ).map((r) => r.results[0])
    } else if (get) rows = await db.all('SELECT * FROM invites ORDER BY created_at DESC')
    else notFound()
    return rows.map((r) => ({
      ...r,
      invite_url: master ? 'https://t.me/' + master + '?start=inv_' + r.code : null,
    }))
  }
  if (action === 'users') {
    if (get) {
      const query = '%' + (q.get('q') || '') + '%'
      return db.all(
        userSQL +
          ` WHERE username LIKE ? OR display_name LIKE ? OR tg_username LIKE ? OR CAST(tg_user_id AS TEXT) LIKE ?
        ORDER BY id DESC LIMIT ? OFFSET ?`,
        query,
        query,
        query,
        query,
        int(Number(q.get('limit') || 50), 1, 200),
        int(Number(q.get('offset'))),
      )
    }
    if (post && !id) {
      const row = await db.one(
        'INSERT INTO accounts(username,password,display_name,role,max_bots) VALUES(?,?,?,?,?) RETURNING id',
        str(b.username, 64, 3),
        await hash(strPassword(b.password)),
        str(b.display_name, 120),
        choice(b.role ?? 'user', ['user', 'admin']),
        int(b.max_bots ?? 3, 0, 100),
      )
      return profile(db, row.id)
    }
    const u = await db.one('SELECT * FROM accounts WHERE id=?', id)
    if (!u) notFound()
    check(
      u.id !== user.id || (method !== 'DELETE' && b.is_active !== false && (!b.role || b.role === 'admin')),
      '不能移除或停用自己',
    )
    if (method === 'DELETE') {
      check(u.id !== 1, '不能删除初始管理员')
      for (const bot of await db.all('SELECT * FROM bots WHERE account=?', u.id)) await removeBot(c, bot)
      await db.run('DELETE FROM accounts WHERE id=?', u.id)
      return
    }
    if (method === 'PUT') {
      const active = b.is_active == null ? u.is_active : Number(choice(b.is_active, [true, false]))
      const password = b.new_password ? await hash(strPassword(b.new_password)) : u.password
      await db.batch([
        db.prepare(
          'UPDATE accounts SET display_name=?,role=?,max_bots=?,is_active=?,password=? WHERE id=?',
          str(b.display_name ?? u.display_name, 120),
          choice(b.role ?? u.role, ['user', 'admin']),
          int(b.max_bots ?? u.max_bots, 0, 100),
          active,
          password,
          u.id,
        ),
        ...(!active || b.new_password ? [db.prepare('DELETE FROM sessions WHERE account=?', u.id)] : []),
      ])
      return profile(db, u.id)
    }
  }
  notFound()
}
