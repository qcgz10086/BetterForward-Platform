import { Problem } from './security.js'

export const now = () => Math.floor(Date.now() / 1000)
export const random = () =>
  btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32))))
    .replaceAll('+', '-')
    .replaceAll('/', '_')
    .slice(0, 43)
export const json = JSON.stringify
export const keys = ['photo', 'sticker', 'video', 'voice', 'file', 'link', 'username']
export const defaults = (value) => Object.fromEntries(keys.map((k) => [k, value]))
export const scope = (bot) => bot.group_id || 0
export function check(ok, message = '参数无效', status = 422) {
  if (!ok) throw new Problem(status, message)
}
export function str(v, max = 4096, min = 1) {
  check(typeof v === 'string' && v.trim().length >= min && v.length <= max)
  return v.trim()
}
export function int(v, min = 0, max = Number.MAX_SAFE_INTEGER) {
  check(Number.isSafeInteger(v) && v >= min && v <= max)
  return v
}
export function choice(value, values) {
  check(values.includes(value))
  return value
}
export function database(env) {
  const prepare = (sql, ...args) => env.DB.prepare(sql).bind(...args.map((v) => v ?? null))
  return {
    prepare,
    batch: (items) => env.DB.batch(items),
    one: (...a) => prepare(...a).first(),
    run: (...a) => prepare(...a).run(),
    all: async (...a) => (await prepare(...a).all()).results,
  }
}
export function allowedUrls(raw = '') {
  return raw
    .split(',')
    .map((x) => x.trim().replace(/\/+$/, ''))
    .filter((x) => {
      try {
        const u = new URL(x)
        return u.protocol === 'https:' && !u.username && !u.password && !u.search && !u.hash
      } catch {
        return false
      }
    })
}
export function running(bot) {
  return bot.enabled && bot.connected && (bot.group_id || bot.panel_only)
}
export function current(bot, target) {
  check(running(bot), '请先启动机器人并选择收件方式', 409)
  check(target === scope(bot), '收件方式已更改，请刷新页面', 409)
}
export const field = (o, names) => Object.fromEntries(names.map((k) => [k, o[k]]))
export const conflict = () => check(false, '数据已变更，请重新读取', 409)
export const notFound = () => check(false, '找不到对应记录', 404)
export const enc = new TextEncoder()
export const sha = async (value) => new Uint8Array(await crypto.subtle.digest('SHA-256', enc.encode(value)))
export const hex = (arr) => Array.from(arr, (n) => n.toString(16).padStart(2, '0')).join('')
export async function readLimited(response, limit) {
  check(Number(response.headers.get('Content-Length') || 0) <= limit, '响应过大', 413)
  const chunks = []
  let size = 0
  for await (const chunk of response.body) {
    size += chunk.length
    check(size <= limit, '响应过大', 413)
    chunks.push(chunk)
  }
  return new Blob(chunks)
}
export async function hmac(key, value) {
  const raw = typeof key === 'string' ? enc.encode(key) : key
  const k = await crypto.subtle.importKey('raw', raw, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign'])
  return new Uint8Array(await crypto.subtle.sign('HMAC', k, enc.encode(value)))
}
