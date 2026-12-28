import { check, keys, random, json } from './common.js'
import { settings, visitors } from './settings.js'
import { broadcast } from './jobs.js'
import { manage } from './telegram.js'

const titles = {
  zh_CN: [
    '管理机器人',
    '自动回复',
    '欢迎语',
    '封禁访客',
    '垃圾词',
    '封禁回复',
    '消息权限',
    '快捷模板',
    '人机验证',
    '时区',
    '广播',
    '运行信息',
    '版本',
    '返回',
    '取消',
    '确认',
    '已保存',
    '编辑',
    '添加',
  ],
  en_US: [
    'Bot settings',
    'Auto reply',
    'Welcome',
    'Banned visitors',
    'Spam keywords',
    'Blocked reply',
    'Permissions',
    'Templates',
    'Verification',
    'Time zone',
    'Broadcast',
    'Runtime',
    'Version',
    'Back',
    'Cancel',
    'Confirm',
    'Saved',
    'Edit',
    'Add',
  ],
  ja_JP: [
    'ボット管理',
    '自動返信',
    '挨拶',
    'ブロック',
    '禁止語',
    'ブロック返信',
    '権限',
    '定型文',
    '本人認証',
    'タイムゾーン',
    '一斉送信',
    '実行情報',
    'バージョン',
    '戻る',
    '取消',
    '確認',
    '保存しました',
    '編集',
    '追加',
  ],
}
const sections = [
  'auto-responses',
  'welcome',
  'banned',
  'spam-keywords',
  'blocked',
  'permissions',
  'templates',
  'captcha',
  'timezone',
  'broadcast',
  'runtime',
  'version',
]
const methods = ['math', 'button', 'emoji', 'qa', 'sticker', 'slider', 'turnstile', 'tguard']
const button = (text, data) => ({ text, callback_data: 'bf:' + data })
const rows = (items) =>
  Array.from({ length: Math.ceil(items.length / 2) }, (_, i) => items.slice(i * 2, i * 2 + 2))
export async function menu(c, m, callback, command) {
  const { db, bot, config, tg } = c
  const lang = titles[bot.language]
  const thread = m.message_thread_id
  const address = [bot.id, bot.group_id, m.from.id, 'menu:' + (thread || 0)]
  const state = await db.one(
    'SELECT * FROM challenges WHERE bot=? AND scope=? AND uid=? AND kind=? AND expires>unixepoch()',
    ...address,
  )
  let action = callback?.data?.startsWith('bf:') ? callback.data.slice(3) : null
  if (command === 'help' || command === 'start') action = 'menu'
  if (command === 'cancel') action = 'cancel'
  if (!action && (!state || command || callback)) return false
  const context = (body, method = 'PUT') => ({ ...c, method, body })
  const ask = (text, buttons = []) =>
    tg('sendMessage', {
      chat_id: bot.group_id,
      message_thread_id: thread,
      text: text.slice(0, 4096),
      reply_markup: { inline_keyboard: buttons },
    })
  const back = [button(lang[13], 'menu')]
  const web = (label, tab) => ({ text: label, url: c.origin + '/bots/' + bot.id + '?tab=' + tab })
  async function pending(kind, prompt, data) {
    const token = random()
    await db.run(
      'INSERT OR REPLACE INTO challenges(bot,scope,uid,kind,token,data,expires) VALUES(?,?,?,?,?,?,unixepoch()+300)',
      ...address,
      token,
      json({ kind, data }),
    )
    await ask(prompt, [[...(data ? [button(lang[15], 'ok:' + token)] : []), button(lang[14], 'cancel')]])
  }
  const clear = () => db.run('DELETE FROM challenges WHERE token=?', state?.token)
  const set = (name, data) => settings(context(data), name)
  const add = (name, data) => settings(context(data, 'POST'), name)
  async function handle() {
    if (action === 'menu' || action === 'cancel') {
      await clear()
      if (action === 'cancel') return ask(lang[14])
      return ask(
        lang[0] +
          ' · @' +
          bot.username +
          '\n/info /stats /ban /unban /verify /terminate /refresh\n/setnote /getnote /r /delete /allow /disallow /permissions /resetpermissions',
        [...rows(sections.map((s, i) => button(lang[i + 1], s))), [web('Web', 'inbox')]],
      )
    }
    if (!action || action.startsWith('ok:')) {
      check(state, '操作已过期')
      const { kind, data } = JSON.parse(state.data)
      if (data && action !== 'ok:' + state.token) return ask('请使用确认按钮或 /cancel')
      check((await clear()).meta.changes, '操作已过期')
      const text = m.text || m.caption || ''
      if (kind === 'broadcast') return pending('send', '确认向当前群的未封禁访客广播？\n' + text, { text })
      if (kind === 'send') await broadcast(context({ ...data, group_id: bot.group_id }, 'POST'))
      if (kind === 'welcome') await set('general', { default_message: text })
      if (kind === 'blocked') await set('general', { blocked_user_reply_message: text })
      if (kind === 'permission') await set('permissions', { permission_restricted_reply_message: text })
      if (kind === 'timezone') await set('general', { time_zone: text })
      if (kind === 'templates') await add(kind, { content: text })
      if (kind === 'spam-keywords') await add(kind, { keywords: text })
      if (kind === 'auto-responses') {
        const [key, value, start_time, end_time] = text.split('\n')
        await add(kind, {
          key: key.replace(/^re:/, ''),
          value,
          is_regex: key.startsWith('re:'),
          start_time,
          end_time,
        })
      }
      if (kind === 'qa') {
        const [question, ...answers] = text.split('\n')
        await set('captcha', { qa: [...config.captcha.qa, { question, answers }] })
      }
      if (kind === 'days') await set('captcha', { captcha_verification_days: Number(text) })
      if (kind === 'sticker') {
        check(m.sticker, '请发送目标贴纸')
        await set('captcha', {
          sticker: { mode: 'match', file_id: m.sticker.file_id, file_unique_id: m.sticker.file_unique_id },
        })
      }
      if (kind === 'reset') await manage(context({}, 'POST'), 'reset-spam-topic')
      return ask(lang[16], [back])
    }
    const [name, value, extra, revision] = action.split(':')
    if (name === 'input')
      return pending(
        value,
        {
          'auto-responses': '逐行输入触发词、回复、开始和结束时间。时间可省略，正则表达式以 re: 开头。',
          qa: '第一行输入问题，之后每行一个答案。',
          sticker: '请发送目标贴纸',
          days: '免验证天数 0–36500',
          timezone: '例如 Asia/Shanghai',
          broadcast: '请输入广播正文，下一步确认发送。',
        }[value] || '请输入新内容，发送 /cancel 取消。',
      )
    if (name === 'reset') return pending('reset', '确认重建垃圾消息话题？', {})
    if (name === 'toggle') {
      const flip = (x) => (x === 'enable' ? 'disable' : 'enable')
      if (value === 'blocked')
        await set('general', { blocked_user_reply_enabled: flip(config.general.blocked_user_reply_enabled) })
      else if (value === 'permission')
        await set('permissions', {
          permission_restricted_reply_enabled: flip(config.permissions.permission_restricted_reply_enabled),
        })
      else if (keys.includes(value))
        await set('permissions', {
          defaults: { ...config.permissions.defaults, [value]: flip(config.permissions.defaults[value]) },
        })
      else if (value === 'any') await set('captcha', { sticker: { ...config.captcha.sticker, mode: 'any' } })
      else {
        const selected = config.captcha.methods
        await set('captcha', {
          methods: selected.includes(value) ? selected.filter((k) => k !== value) : [...selected, value],
        })
      }
      return ask(lang[16], [back])
    }
    if (name === 'unban') {
      await visitors(context({}, 'POST'), value, 'unban')
      return ask(lang[16], [back])
    }
    if (name === 'remove') {
      if (value === 'qa' || value === 'spam-keywords')
        check(
          revision === String(c.revisions[value === 'qa' ? 'captcha' : 'keywords'] || 0),
          '内容已更新，请重新打开菜单。',
          409,
        )
      if (value === 'qa')
        await set('captcha', { qa: config.captcha.qa.filter((_, i) => i !== Number(extra)) })
      else if (value === 'spam-keywords')
        await settings(context({ keywords: [config.keywords.items[Number(extra)]] }, 'DELETE'), value)
      else if (['templates', 'auto-responses'].includes(value))
        await settings(context({}, 'DELETE'), value, extra)
      return ask(lang[16], [back])
    }
    if (name === 'banned') {
      const banned = await db.all(
        'SELECT uid,name FROM visitors WHERE bot=? AND scope=? AND banned=1 LIMIT 40',
        bot.id,
        bot.group_id,
      )
      return ask(lang[3], [
        ...banned.map((v) => [button('解除 ' + v.name + ' ' + v.uid, 'unban:' + v.uid)]),
        [web('Web', 'visitors')],
        back,
      ])
    }
    if (['auto-responses', 'templates', 'spam-keywords'].includes(name)) {
      const items = await settings(context({}, 'GET'), name)
      const page = Number(value || 0)
      const buttons = items
        .slice(page * 10, page * 10 + 10)
        .map((r, i) => [
          button(
            '删除 · ' + String(r.content || r.key || r).slice(0, 25),
            'remove:' + name + ':' + (r.id ?? page * 10 + i) + ':' + (c.revisions.keywords || 0),
          ),
        ])
      if (items.length > (page + 1) * 10) buttons.push([button('→', name + ':' + (page + 1))])
      if (name === 'spam-keywords') buttons.push([button('重建垃圾话题', 'reset')])
      return ask(lang[sections.indexOf(name) + 1], [
        [
          button(lang[18], 'input:' + name),
          web('Web', name === 'auto-responses' ? 'auto' : name === 'templates' ? name : 'permissions'),
        ],
        ...buttons,
        back,
      ])
    }
    if (name === 'permissions')
      return ask(lang[6], [
        ...rows(keys.map((k) => button(k + ' · ' + config.permissions.defaults[k], 'toggle:' + k))),
        [
          button('拦截回复 · ' + config.permissions.permission_restricted_reply_enabled, 'toggle:permission'),
          button(lang[17], 'input:permission'),
        ],
        back,
      ])
    if (name === 'captcha')
      return ask(lang[8], [
        ...rows(
          methods.map((k) => button((config.captcha.methods.includes(k) ? '✓ ' : '') + k, 'toggle:' + k)),
        ),
        [button('指定贴纸', 'input:sticker'), button('任意贴纸', 'toggle:any')],
        [button('题库 +', 'input:qa'), button('有效期', 'input:days')],
        ...config.captcha.qa.map((q, i) => [
          button('删除 · ' + q.question.slice(0, 24), 'remove:qa:' + i + ':' + (c.revisions.captcha || 0)),
        ]),
        [web('TGuard', 'captcha')],
        back,
      ])
    if (name === 'blocked')
      return ask(config.general.blocked_user_reply_message || lang[5], [
        [
          button(config.general.blocked_user_reply_enabled, 'toggle:blocked'),
          button(lang[17], 'input:blocked'),
        ],
        back,
      ])
    if (name === 'welcome' || name === 'timezone')
      return ask(
        (name === 'welcome' ? config.general.default_message : config.general.time_zone) || lang[2],
        [[button(lang[17], 'input:' + name)], back],
      )
    if (name === 'broadcast') return pending('broadcast', '请输入广播正文，下一步确认发送。')
    if (name === 'runtime')
      return ask('Cloudflare Workers · ' + (c.request.cf?.colo || 'local') + '\n' + c.origin, [back])
    if (name === 'version') return ask('BetterForward Cloudflare 1.0.0-cf.3', [back])
    return false
  }
  try {
    return (await handle()) !== false
  } catch (e) {
    if (!e.status) throw e
    await ask(e.message, [back])
    return true
  }
}
