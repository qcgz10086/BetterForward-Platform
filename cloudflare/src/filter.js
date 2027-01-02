const seeds = [
  [
    '你好请问有人在吗',
    '请问这个商品多少钱',
    '如何联系客服',
    '麻烦帮我查询订单',
    '什么时候发货',
    '登录失败需要帮助',
    '请问怎么退款',
    '这个链接打不开',
    '谢谢收到',
    '你好我想咨询一下',
    'how much is this',
    'hello can you help me',
    'thank you',
    'where is my order',
    'refund please',
  ],
  [
    '免费领取红包点击链接加群',
    '刷单兼职日赚千元加微信',
    '稳赚不赔投资理财高额回报',
    '网络博彩送彩金',
    '加群领取福利免费赚钱',
    '日赚过万零门槛兼职赚钱',
    '点击链接免费领取现金奖励',
    '加微信代理推广引流',
    '免费领币空投点击链接',
    '免费推广涨粉拉群',
    'join now claim free crypto airdrop',
    'guaranteed profit investment bitcoin',
    'click here to win free cash prize',
    'earn money fast click now',
  ],
]

import { now } from './common.js'
import { analyze } from './settings.js'

const clean = (text) =>
  text
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]/gu, '')
function pairs(text) {
  const chars = Array.from(clean(text.slice(0, 2048)))
  return new Set(chars.slice(1).map((x, i) => chars[i] + x))
}
function train(counts, sample) {
  for (const key of pairs(sample)) counts.set(key, (counts.get(key) || 0) + 1)
}
const seedCounts = seeds.map((list) => {
  const counts = new Map()
  for (const sample of list) train(counts, sample)
  return counts
})
async function localVerdict(c, v, text, threshold) {
  const features = pairs(text)
  if (features.size < 3) return 'unknown'
  const counts = seedCounts.map((values) => new Map(values))
  for (const r of await c.db.all(
    'SELECT label,body FROM feedback WHERE bot=? AND scope=? ORDER BY event DESC LIMIT 200',
    v.bot,
    v.scope,
  ))
    train(counts[r.label], r.body)
  const vocab = new Set([...counts[0].keys(), ...counts[1].keys()])
  const seen = [...features].filter((x) => vocab.has(x))
  if (seen.length < 3) return 'unknown'
  const score = counts.map((map) => {
    const total = [...map.values()].reduce((a, b) => a + b, 0) + vocab.size * 0.5
    return seen.reduce((value, k) => value + Math.log(((map.get(k) || 0) + 0.5) / total), 0)
  })
  const spamScore = Math.round(100 / (1 + Math.exp(score[0] - score[1])))
  if (spamScore >= threshold) return 'spam'
  // 未知字对不参与评分。样本覆盖不足或只分析了前缀时，不凭低分直接放行。
  if (spamScore <= 5 && seen.length >= features.size * 0.8 && text.length <= 2048) return 'normal'
  return 'unknown'
}
export function content(m) {
  const body = m.contact
    ? [m.contact.first_name, m.contact.last_name, m.contact.phone_number].filter(Boolean).join(' ')
    : m.text || m.caption || ''
  const kind =
    [
      'photo',
      'sticker',
      'animation',
      'video',
      'video_note',
      'document',
      'voice',
      'audio',
      'contact',
      'location',
      'poll',
    ].find((k) => m[k]) || 'text'
  const file_id = kind === 'photo' ? m.photo.at(-1)?.file_id : m[kind]?.file_id
  const entities = m.entities || m.caption_entities || []
  const links = [
    ...new Set([
      ...(body.match(/(?:https?:\/\/|www\.|t\.me\/|(?:[a-z0-9-]+\.)+[a-z]{2,24}\b)[^\s<>"，。！？、]*/gi) ||
        []),
      ...entities
        .filter((e) => ['text_link', 'url'].includes(e.type))
        .map((e) => e.url || body.slice(e.offset, e.offset + e.length)),
    ]),
  ]
  return { kind, body, file_id, links }
}
export function denied(c, v, data) {
  const map = {
    sticker: 'sticker',
    animation: 'sticker',
    photo: 'photo',
    video: 'video',
    video_note: 'video',
    audio: 'file',
    voice: 'voice',
    document: 'file',
  }
  const rules = JSON.parse(v.permissions)
  return [
    map[data.kind],
    data.links.length ? 'link' : null,
    /@[\w]{3,}/.test(data.body) ? 'username' : null,
  ].find(
    (k) =>
      k && (rules[k] === 'deny' || (rules[k] !== 'allow' && c.config.permissions.defaults[k] === 'disable')),
  )
}
export async function classify(c, v, m, data, edited) {
  const {
    keywords,
    desk,
    ai: { config: a },
  } = c.config
  const { body, links, kind } = data
  const lower = body.toLowerCase()
  const normal = desk.normalize ? clean(body) : ''
  const hasLink =
    links.length ||
    (desk.normalize &&
      /(?:https?:\/\/|www\.|t\.me\/|\w+\.[a-z]{2,})/i.test(
        body.normalize('NFKC').replace(/[\s\p{Cf}]/gu, ''),
      ))
  const keyword = keywords.items.find((k) => {
    if (lower.includes(k.toLowerCase())) return true
    const normalized = normal && clean(k)
    return normalized && normal.includes(normalized)
  })
  if (keyword) return '关键词 · ' + keyword
  if (desk.first_link && !v.message_count && hasLink) return '首条外链'
  const needsReview = !!(hasLink || body.includes('@') || kind !== 'text' || m.forward_origin)
  if (
    desk.observe_minutes &&
    (!v.message_count || now() - v.first_seen < desk.observe_minutes * 60) &&
    needsReview
  )
    return '新访客观察期'
  if (!body) return null
  const verdict = desk.local_ml ? await localVerdict(c, v, body, desk.ml_threshold) : 'unknown'
  if (verdict === 'spam') return '本地分类'
  // 链接、转发和附件不能仅靠正文判定为正常。
  const moderate = a.moderation && (verdict === 'unknown' || needsReview)
  if (!moderate && !a.translation) return null
  const result = await analyze(c, body, a.translation ? a.admin_language : null, moderate).catch(() => ({}))
  if (moderate && result.score >= a.threshold) return 'AI 广告评分 ' + result.score
  if (result.language && !edited)
    await c.db.run(
      'UPDATE visitors SET lang=?,lang_at=unixepoch() WHERE bot=? AND scope=? AND uid=?',
      result.language,
      v.bot,
      v.scope,
      v.uid,
    )
  if (result.translation !== body) data.translation = result.translation
  return null
}
