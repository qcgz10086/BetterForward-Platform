import { unzipSync } from 'fflate'

const text = (bytes) => new TextDecoder().decode(bytes)
export async function decryptArchive(file, password) {
  const bytes = new Uint8Array(await file.arrayBuffer())
  const header = bytes.slice(0, 32)
  const raw = await crypto.subtle.importKey('raw', new TextEncoder().encode(password), 'PBKDF2', false, [
    'deriveKey',
  ])
  const key = await crypto.subtle.deriveKey(
    { name: 'PBKDF2', hash: 'SHA-256', iterations: 600000, salt: header.slice(4, 20) },
    raw,
    { name: 'AES-GCM', length: 256 },
    false,
    ['decrypt'],
  )
  const result = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: header.slice(20), additionalData: header },
    key,
    bytes.slice(32),
  )
  return new Uint8Array(result)
}
export async function unpack(file, password) {
  const files = unzipSync(await decryptArchive(file, password), {
    filter: (f) =>
      ['manifest.json', 'storage.db', 'spam_keywords.json'].includes(f.name) &&
      f.originalSize <= 128 * 1024 * 1024,
  })
  const meta = JSON.parse(text(files['manifest.json']))
  if (meta.kind !== 'bot' || !files['storage.db']) throw new Error('请选择单机器人备份')
  return { meta, bytes: files['storage.db'], words: text(files['spam_keywords.json']) }
}
export function convertTables(db, { meta, words }) {
  const names = new Set(db.exec("SELECT name FROM sqlite_master WHERE type='table'")[0]?.values.flat())
  if (!names.has('settings') || !names.has('topics')) throw new Error('请选择 BetterForward 的 SQLite 数据库')
  function rows(table) {
    if (!names.has(table)) return []
    const result = db.exec('SELECT * FROM ' + table)[0]
    return result
      ? result.values.map((values) => Object.fromEntries(result.columns.map((k, i) => [k, values[i]])))
      : []
  }
  const group = meta.group_id || 0
  const settings = Object.fromEntries(rows('settings').map((r) => [r.key, r.value]))
  if (settings.platform_group_id && Number(settings.platform_group_id) !== group)
    throw new Error('原话题群与快照不一致')
  const cfg = []
  const add = (name, data) => cfg.push({ name, data: JSON.stringify(data) })
  const general = {}
  for (const key of [
    'default_message',
    'time_zone',
    'blocked_user_reply_enabled',
    'blocked_user_reply_message',
    'tguard_api_url',
    'tguard_api_key',
  ])
    if (settings[key]) general[key] = settings[key]
  add('general', general)
  const defaults = {}
  for (const key of ['photo', 'sticker', 'video', 'voice', 'file', 'link', 'username'])
    defaults[key] = settings['permission_default_' + key] || 'enable'
  add('permissions', {
    defaults,
    permission_restricted_reply_enabled: settings.permission_restricted_reply_enabled || 'enable',
    permission_restricted_reply_message: settings.permission_restricted_reply_message || '消息权限受限',
  })
  if (settings.captcha) {
    let value
    try {
      value = JSON.parse(settings.captcha)
    } catch {
      value = { methods: settings.captcha === 'disable' ? [] : [settings.captcha] }
    }
    if (Array.isArray(value)) value = { methods: value }
    if (value?.methods)
      add('captcha', { ...value, captcha_verification_days: Number(settings.captcha_verification_days || 0) })
  }
  if (words) add('keywords', { items: JSON.parse(words).keywords })
  if (rows('desk_settings')[0]) add('desk', JSON.parse(rows('desk_settings')[0].config))
  const people = new Map()
  function visitor(uid, scope = group) {
    const key = scope + ':' + uid
    if (!people.has(key))
      people.set(key, {
        uid,
        scope,
        name: String(uid),
        permissions: {},
        banned: 0,
        answered: 0,
        first_seen: Math.floor(Date.now() / 1000),
        last_seen: 0,
        color: 'teal',
      })
    return people.get(key)
  }
  const threads = new Map()
  for (const t of [...rows('topics'), ...rows('platform_archived_topics')])
    if (t.user_id > 0) {
      const v = visitor(t.user_id, t.group_id ?? group)
      Object.assign(v, { note: t.note, thread: t.thread_id || null })
      if (t.thread_id) threads.set(v.scope + ':' + t.thread_id, v.uid)
    }
  for (const p of rows('desk_people'))
    Object.assign(visitor(p.uid, p.scope), { name: p.name || String(p.uid), username: p.username })
  for (const p of rows('desk_profiles')) Object.assign(visitor(p.uid, p.scope), p)
  for (const p of rows('verified_users'))
    visitor(p.user_id).verified_at = p.verified_at || Math.floor(Date.now() / 1000)
  for (const p of rows('blocked_users')) visitor(p.user_id).banned = 1
  for (const p of rows('user_tags')) visitor(p.user_id).tag = p.tag
  for (const p of rows('user_permission_overrides'))
    visitor(p.user_id).permissions[p.permission_key] = p.override
  for (const p of rows('user_stats')) {
    const v = visitor(p.user_id)
    v.first_seen = p.first_seen || 0
    v.last_seen = p.last_seen || 0
    v.message_count = p.message_count || 0
    v.locale = p.language
  }
  const mapping = new Map()
  for (const r of [...rows('messages'), ...rows('platform_archived_messages')]) {
    const scope = r.group_id ?? group,
      uid = threads.get(scope + ':' + r.topic_id)
    if (uid) {
      const key = [scope, uid, r.in_group ? 'group' : 'in', r.received_id].join(':')
      if (!mapping.has(key)) mapping.set(key, [])
      mapping.get(key).push(r.forwarded_id)
    }
  }
  const events = rows('desk_messages').map((r) => {
    const person = visitor(r.uid, r.scope)
    if (r.origin === 'in' && r.replied_through === r.id)
      person.answered = Math.max(person.answered || 0, r.id)
    const [target, ...parts] = mapping.get([r.scope, r.uid, r.origin, r.mid].join(':')) || []
    const group_mid = r.origin === 'group' ? r.mid : target
    const mid = r.origin === 'group' ? target : r.mid
    const { raw, ...entry } = r
    return {
      ...entry,
      group_mid,
      mid,
      translation_ids: JSON.stringify(parts),
      translated_mid: parts[0],
      through_id: r.replied_through,
      status: 'sent',
    }
  })
  const rules = [
    ...rows('auto_response').map((r) => ({
      kind: 'auto-responses',
      data: JSON.stringify({ ...r, type: r.type || 'text' }),
    })),
    ...rows('reply_templates').map((r) => ({
      kind: 'templates',
      data: JSON.stringify({ content: r.content }),
    })),
  ]
  return {
    format: 'legacy',
    kind: 'bot',
    meta: {
      id: meta.tg_bot_id,
      language: meta.language,
      group_id: meta.group_id,
      panel_only: meta.panel_only,
      spam_thread: Number(settings.spam_topic) || null,
    },
    spam_topics: rows('platform_spam_topics').map((r) => ({
      scope: r.group_id,
      thread: Number(r.topic) || null,
    })),
    settings: cfg,
    events,
    rules,
    visitors: [...people.values()].map((v) => ({ ...v, permissions: JSON.stringify(v.permissions) })),
    feedback: rows('desk_feedback').map((r) => ({ ...r, event: r.message })),
  }
}
