import { Problem, open, seal, webhookSecret } from './security.js'
import { allowedUrls, check, choice, int, random, notFound, running, readLimited } from './common.js'

const official = 'https://api.telegram.org'
export async function telegram(token, method, params = {}, endpoint = official) {
  let result
  try {
    const form = params instanceof FormData
    const response = await fetch((endpoint || official) + '/bot' + token + '/' + method, {
      method: 'POST',
      headers: form ? {} : { 'Content-Type': 'application/json' },
      body: form ? params : JSON.stringify(params),
      redirect: 'manual',
      signal: AbortSignal.timeout(12000),
    })
    result = await response.json()
  } catch {
    throw new Problem(502, 'Telegram 暂时无法连接，请检查送达情况')
  }
  if (!result.ok) {
    if (result.error_code === 401) throw new Problem(422, '机器人 Token 无效')
    if (result.error_code === 403) throw new Problem(403, '机器人无权发送消息，请检查接收人和群权限')
    throw new Problem(502, 'Telegram 请求失败，请检查权限与连接设置')
  }
  return result.result
}
function endpoint(env, value) {
  const url = (value || '').trim().replace(/\/+$/, '')
  check(
    !url || url === official || allowedUrls(env.TG_API_URLS).includes(url),
    '请先由站长将 API 地址加入 TG_API_URLS',
  )
  return url
}
export function client(c, bot) {
  const host = endpoint(c.env, bot.endpoint)
  let key
  return async (method, params) => telegram(await (key ??= open(c.env, bot)), method, params, host)
}
export function describe(bot) {
  return {
    id: bot.id,
    tg_bot_id: bot.id,
    tg_bot_name: bot.title,
    tg_bot_username: bot.username,
    bot_uid: bot.uid,
    group_id: bot.group_id,
    group_title: bot.group_title,
    language: bot.language,
    tg_api_url: bot.endpoint,
    panel_only: bot.panel_only,
    is_enabled: bot.enabled,
    token_mask: bot.mask || '••••••',
    relay_owner: bot.owner,
    status: !bot.enabled ? 'stopped' : !bot.connected ? 'error' : running(bot) ? 'running' : 'pending_group',
    status_message: bot.failure,
  }
}
async function group(tg, id, botId) {
  int(id, -(2 ** 52), -1)
  const chat = await tg('getChat', { chat_id: id })
  const rights = await tg('getChatMember', { chat_id: id, user_id: botId })
  return {
    group_title: chat.title,
    is_forum: !!chat.is_forum,
    can_manage_topics: !!rights.can_manage_topics,
    can_delete_messages: !!rights.can_delete_messages,
  }
}
const commands = {
  help: ['帮助', 'Help', 'ヘルプ'],
  profile: ['编辑个人主页', 'Edit profile', 'プロフィール編集'],
  delete: ['删除引用消息', 'Delete a message', 'メッセージを削除'],
  ban: ['封禁访客', 'Ban visitor', 'ブロック'],
  unban: ['解除封禁', 'Unban visitor', 'ブロック解除'],
  terminate: ['删除话题', 'Delete topic', 'トピックを削除'],
  verify: ['设置验证状态', 'Set verification', '認証状態を設定'],
  setnote: ['修改备注', 'Set note', 'メモを設定'],
  getnote: ['查看备注', 'Show note', 'メモを表示'],
  refresh: ['更新话题', 'Refresh topic', 'トピックを更新'],
  allow: ['允许权限', 'Allow permissions', '権限を許可'],
  disallow: ['禁用权限', 'Deny permissions', '権限を拒否'],
  permissions: ['查看权限', 'Show permissions', '権限を表示'],
  resetpermissions: ['重置权限', 'Reset permissions', '権限をリセット'],
  stats: ['统计', 'Statistics', '統計'],
  info: ['访客信息', 'Visitor info', '訪問者情報'],
  r: ['快捷回复', 'Reply template', '定型文'],
}
async function publishCommands(tg, bot) {
  const i = ['zh_CN', 'en_US', 'ja_JP'].indexOf(bot.language)
  const register = (scope, names) =>
    tg('setMyCommands', {
      scope,
      commands: names.map((command) => ({
        command,
        description: commands[command][i] || commands[command][0],
      })),
    })
  const plans = [
    register(
      { type: 'all_private_chats' },
      bot.group_id ? ['help', 'profile', 'delete'] : ['help', 'profile'],
    ),
  ]
  if (bot.group_id)
    plans.push(
      register(
        { type: 'chat', chat_id: bot.group_id },
        Object.keys(commands).filter((k) => k !== 'profile'),
      ),
    )
  await Promise.allSettled(plans)
}
export async function install(c, bot) {
  const url = c.origin + '/webhook/' + bot.id
  check(c.origin.startsWith('https://'), '需要公网 HTTPS 地址')
  try {
    const tg = client(c, bot)
    await tg('setWebhook', {
      url,
      secret_token: await webhookSecret(c.env, bot.id),
      max_connections: 1,
      allowed_updates: [
        'message',
        'edited_message',
        'callback_query',
        'my_chat_member',
        'message_reaction',
        'message_reaction_count',
      ],
    })
    await c.db.run('UPDATE bots SET connected=1,hook=?,failure=NULL WHERE id=?', url, bot.id)
    await publishCommands(tg, bot)
  } catch (e) {
    await c.db.run('UPDATE bots SET connected=0,failure=? WHERE id=?', 'Webhook 注册失败，请重试', bot.id)
    if (c.env.MASTER_BOT_TOKEN) {
      const u = await c.db.one('SELECT tg_user_id FROM accounts WHERE id=?', bot.account)
      if (u?.tg_user_id)
        await telegram(c.env.MASTER_BOT_TOKEN, 'sendMessage', {
          chat_id: u.tg_user_id,
          text: '@' + bot.username + ' 注册 Webhook 失败，请检查控制台。',
        }).catch(() => {})
    }
  }
  return c.db.one('SELECT * FROM bots WHERE id=?', bot.id)
}
export async function saveBot(c, b, existing = null, account = c.user.id, stage = false) {
  const { db, env } = c
  const api = endpoint(env, b.tg_api_url ?? existing?.endpoint)
  const token = b.token ?? (existing && (await open(env, existing)))
  check(typeof token === 'string' && /^\d{4,16}:[A-Za-z0-9_-]{25,100}$/.test(token), '请输入完整的 Bot Token')
  const tg = (method, params) => telegram(token, method, params, api)
  const me = await tg('getMe')
  const id = int(me.id, 1)
  check(
    String(id) === token.split(':')[0] && (!existing || existing.id === id),
    '新 Token 必须属于当前机器人',
  )
  check(String(id) !== env.MASTER_BOT_TOKEN?.split(':')[0], '母机器人不可托管', 409)
  const language = choice(b.language ?? existing?.language ?? 'zh_CN', ['zh_CN', 'ja_JP', 'en_US'])
  check(!(b.panel_only && b.group_id), '请选择一种收件方式')
  const gid = b.panel_only ? null : 'group_id' in b ? b.group_id : (existing?.group_id ?? null)
  const panel = gid ? 0 : Number(b.panel_only ?? existing?.panel_only ?? false)
  let chat
  if (gid != null) {
    chat = await group(tg, gid, id)
    check(
      chat.is_forum && chat.can_manage_topics && chat.can_delete_messages,
      '请开启话题，并授予管理话题与删除消息权限',
    )
  }
  const values = [
    me.username,
    me.first_name || me.username,
    await seal(env, id, token),
    '••••' + token.slice(-4),
    language,
    api,
    gid,
    chat?.group_title,
    panel,
  ]
  if (existing) {
    await db.run(
      `UPDATE bots SET username=?,title=?,token=?,mask=?,language=?,endpoint=?,group_id=?,group_title=?,panel_only=?,
      spam_thread=CASE WHEN group_id IS ? THEN spam_thread END WHERE id=? AND account=?`,
      ...values,
      gid,
      id,
      account,
    )
  } else {
    const result = await db.run(
      `INSERT INTO bots(username,title,token,mask,language,endpoint,group_id,group_title,panel_only,id,uid,account,enabled)
      SELECT ?,?,?,?,?,?,?,?,?,?,?,id,? FROM accounts WHERE id=? AND is_active=1 AND
      (role='admin' OR max_bots>(SELECT count(*) FROM bots WHERE account=accounts.id))`,
      ...values,
      id,
      crypto.randomUUID().replaceAll('-', ''),
      stage ? 0 : 1,
      account,
    )
    check(result.meta.changes, '已达机器人数量上限或账号已停用', 409)
  }
  const bot = await db.one('SELECT * FROM bots WHERE id=?', id)
  return bot.enabled ? install(c, bot) : bot
}
export async function removeBot(c, bot) {
  const tg = client(c, bot)
  try {
    const info = await tg('getWebhookInfo')
    if (info.url === (bot.hook || c.origin + '/webhook/' + bot.id)) await tg('deleteWebhook')
  } catch (e) {
    if (e.status !== 422) throw e
  }
  await c.db.run('DELETE FROM bots WHERE id=? AND account=?', bot.id, bot.account)
}
export async function manage(c, action) {
  const { bot, db, tg, method, body } = c
  if (!action && method === 'GET') return describe(bot)
  if (!action && method === 'PUT') return describe(await saveBot(c, body, bot))
  if (!action && method === 'DELETE') return removeBot(c, bot)
  if (method === 'GET' && action === 'candidate-groups')
    return db.all('SELECT * FROM candidates WHERE bot=?', bot.id)
  if (method !== 'POST') notFound()
  switch (action) {
    case 'toggle': {
      const enabled = Number(choice(body.enabled, [false, true]))
      await db.run('UPDATE bots SET enabled=? WHERE id=?', enabled, bot.id)
      return describe(enabled ? await install(c, bot) : { ...bot, enabled })
    }
    case 'check': {
      const me = await tg('getMe')
      const checks = {
        token: me.id === bot.id,
        webhook: (await tg('getWebhookInfo')).url === c.origin + '/webhook/' + bot.id,
      }
      if (bot.group_id) Object.assign(checks, await group(tg, bot.group_id, bot.id))
      return { ...describe(bot), checks }
    }
    case 'reset-spam-topic': {
      check(bot.group_id && running(bot))
      const result = await tg('createForumTopic', { chat_id: bot.group_id, name: '垃圾消息' })
      await db.run('UPDATE bots SET spam_thread=? WHERE id=?', result.message_thread_id, bot.id)
      return { ok: true }
    }
    case 'pair': {
      check(running(bot) && bot.panel_only && !bot.owner, '请先启用面板收件并解除原绑定')
      const code = random()
      await db.run('UPDATE bots SET pairing=?,valid_until=unixepoch()+300 WHERE id=?', code, bot.id)
      return { url: 'https://t.me/' + bot.username + '?start=bf_' + code }
    }
    case 'unlink':
      await db.run('UPDATE bots SET owner=NULL,pairing=NULL,valid_until=NULL WHERE id=?', bot.id)
      return { ok: true }
    default:
      notFound()
  }
}
export async function photo(c, file, kind) {
  const { file_path: path, file_size: size } = await c.tg('getFile', { file_id: file })
  const limit = 10 * 1024 * 1024
  check(!size || size <= limit, '附件超过 10 MiB', 413)
  const token = await open(c.env, c.bot)
  const resp = await fetch((c.bot.endpoint || official) + '/file/bot' + token + '/' + path, {
    redirect: 'manual',
    signal: AbortSignal.timeout(15000),
  })
  check(resp.ok, 'Telegram 附件读取失败', 502)
  const blob = await readLimited(resp, limit)
  check(blob.size && (!size || blob.size === size), '附件下载不完整', 502)
  return new Response(blob, {
    headers: {
      'Content-Type': kind === 'photo' ? 'image/jpeg' : 'application/octet-stream',
      'X-Content-Type-Options': 'nosniff',
      'Content-Security-Policy': "default-src 'none'",
    },
  })
}
