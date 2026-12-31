import { readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { createHash, pbkdf2Sync, randomBytes } from 'node:crypto'
import initSqlJs from 'sql.js'
import { unzipSync } from 'fflate'
import { seal } from '../src/security.js'
import { convertTables, decryptArchive } from '../ui/snapshot.js'

function oldKey(raw) {
  if (/^[0-9a-f]{64}$/i.test(raw)) return Buffer.from(raw, 'hex')
  if (/^[A-Za-z0-9_+/=-]+$/.test(raw) && Buffer.from(raw, 'base64url').length === 32)
    return Buffer.from(raw, 'base64url')
  return createHash('sha256').update(raw).digest()
}

export async function convertSite(file, password, master, env) {
  const SQL = await initSqlJs()
  const archive = unzipSync(await decryptArchive(file, password))
  const manifest = JSON.parse(new TextDecoder().decode(archive['manifest.json']))
  if (manifest.kind !== 'platform' || !archive['platform.db']) throw new Error('请提供 Docker 版整站备份')
  const db = new SQL.Database(archive['platform.db'])
  const sourceKey = await crypto.subtle.importKey('raw', oldKey(master), 'AES-GCM', false, ['decrypt'])
  async function rewrap(raw, id) {
    const [version, iv, data] = raw.split(':')
    if (version !== 'v1') throw new Error('旧版密钥格式不支持')
    const bytes = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: Buffer.from(iv, 'base64url') },
      sourceKey,
      Buffer.from(data, 'base64url'),
    )
    const token = new TextDecoder().decode(bytes)
    if (typeof id === 'number' && !token.startsWith(id + ':')) throw new Error('机器人 ID 与 Token 不一致')
    return seal(env, id, token)
  }
  const table = (name) => {
    const result = db.exec('SELECT * FROM ' + name)[0]
    return result ? result.values.map((v) => Object.fromEntries(result.columns.map((k, i) => [k, v[i]]))) : []
  }
  try {
    const settings = Object.fromEntries(table('platform_settings').map((s) => [s.key, s.value]))
    const accounts = table('users').map(({ password_hash, ...user }) => ({ ...user, password: null }))
    const first = accounts.find((a) => a.id === 1)
    if (first?.role !== 'admin' || !first.is_active || !first.username)
      throw new Error('请先在原平台启用 ID 1 的管理员并设置用户名')
    const snapshot = {
      format: 'cf2',
      kind: 'platform',
      accounts,
      invites: table('invite_codes'),
      bots: [],
      settings: [],
      rules: [],
      visitors: [],
      events: [],
      feedback: [],
      updates: [],
      candidates: [],
      spam_topics: [],
      platform: [
        {
          id: 1,
          registration_mode: settings.registration_mode || 'invite_only',
          default_max_bots: Number(settings.default_max_bots || 3),
        },
      ],
    }
    const ai = table('bot_ai'),
      candidates = table('candidate_groups')
    let offset = 0
    for (const bot of table('tenant_bots')) {
      const id = bot.tg_bot_id,
        dir = 'tenants/bot_' + bot.id + '/'
      if (!archive[dir + 'storage.db']) throw new Error('备份缺少 ' + dir + 'storage.db')
      const tenant = new SQL.Database(archive[dir + 'storage.db'])
      let rows
      try {
        rows = convertTables(tenant, {
          meta: bot,
          words: new TextDecoder().decode(archive[dir + 'spam_keywords.json']),
        })
      } finally {
        tenant.close()
      }
      snapshot.bots.push({
        id,
        uid: bot.bot_uid,
        account: bot.owner_id,
        username: bot.tg_bot_username,
        title: bot.tg_bot_name,
        token: await rewrap(bot.encrypted_token, id),
        language: bot.language,
        enabled: bot.is_enabled,
        endpoint: bot.tg_api_url || '',
        group_id: bot.group_id,
        group_title: bot.group_title,
        panel_only: bot.panel_only,
        spam_thread: rows.meta.spam_thread,
      })
      const aiRow = ai.find((r) => r.bot_id === bot.id)
      if (aiRow) {
        const { custom = false, ...config } = JSON.parse(aiRow.config)
        rows.settings.push({
          name: 'ai',
          revision: aiRow.revision,
          data: JSON.stringify({
            config,
            custom: custom === true,
            key: aiRow.encrypted_key ? await rewrap(aiRow.encrypted_key, 'ai:' + id) : null,
          }),
        })
      }
      rows.candidates = candidates.filter((r) => r.bot_id === bot.id)
      let top = offset
      for (const e of rows.events) {
        e.id += offset
        if (e.through_id) e.through_id += offset
        top = Math.max(top, e.id)
      }
      for (const f of rows.feedback) f.event += offset
      for (const v of rows.visitors) if (v.answered) v.answered += offset
      offset = top
      for (const name of [
        'settings',
        'rules',
        'visitors',
        'events',
        'feedback',
        'candidates',
        'spam_topics',
      ]) {
        for (const r of rows[name])
          snapshot[name].push({
            ...r,
            bot: id,
            ...(name === 'settings' ? { revision: r.revision || 1 } : {}),
          })
      }
    }
    const header = Buffer.concat([Buffer.from('BFC2'), randomBytes(28)])
    const key = await crypto.subtle.importKey(
      'raw',
      pbkdf2Sync(password, header.subarray(4, 20), 100000, 32, 'sha256'),
      'AES-GCM',
      false,
      ['encrypt'],
    )
    const bytes = Buffer.from(JSON.stringify(snapshot))
    if (bytes.length > 14 * 1024 * 1024) throw new Error('快照超过 14 MiB，请分机器人迁移')
    const encrypted = await crypto.subtle.encrypt(
      { name: 'AES-GCM', iv: header.subarray(20), additionalData: header },
      key,
      bytes,
    )
    return Buffer.concat([header, Buffer.from(encrypted)])
  } finally {
    db.close()
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const secrets = JSON.parse(readFileSync('.secrets.json', 'utf8'))
  const { password, master } = JSON.parse(readFileSync('.migration.json', 'utf8'))
  const file = new Blob([readFileSync(process.argv[2] || 'platform.bfb')])
  const result = await convertSite(file, password, master, secrets)
  writeFileSync('converted.bfb', result, { flag: 'wx', mode: 0o600 })
  console.log(
    '已生成 converted.bfb。ID 1 使用目标站点的管理员密码，其他用户需要重设密码或通过已绑定的 Telegram 登录。',
  )
}
