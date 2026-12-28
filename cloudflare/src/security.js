const encoder = new TextEncoder()
const bytes = (value) => encoder.encode(value)
const digest = (value) => crypto.subtle.digest('SHA-256', bytes(value))
const base64 = (buffer) => btoa(String.fromCharCode(...new Uint8Array(buffer)))
const decode = (value) => Uint8Array.from(atob(value), (c) => c.charCodeAt(0))

export class Problem extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

export async function matches(value, expected) {
  return crypto.subtle.timingSafeEqual(await digest(value), await digest(expected))
}

function tokenKey(env) {
  return crypto.subtle.importKey('raw', decode(env.TOKEN_KEY), 'AES-GCM', false, ['encrypt', 'decrypt'])
}

export async function seal(env, id, token) {
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const data = await crypto.subtle.encrypt(
    { name: 'AES-GCM', iv, additionalData: bytes(id) },
    await tokenKey(env),
    bytes(token),
  )
  return base64(iv) + '.' + base64(data)
}

export async function open(env, bot) {
  const [iv, data] = bot.token.split('.').map(decode)
  const raw = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv, additionalData: bytes(bot.id) },
    await tokenKey(env),
    data,
  )
  return new TextDecoder().decode(raw)
}

export async function webhookSecret(env, id) {
  const key = await crypto.subtle.importKey(
    'raw',
    decode(env.TOKEN_KEY),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  )
  return base64(await crypto.subtle.sign('HMAC', key, bytes('webhook:' + id)))
    .replaceAll('+', '-')
    .replaceAll('/', '_')
    .replace(/=+$/, '')
}

export async function jsonBody(request) {
  if (!request.headers.get('Content-Type')?.toLowerCase().startsWith('application/json'))
    throw new Problem(415, '需要 JSON 请求')
  const reader = request.body?.getReader()
  const decoder = new TextDecoder()
  let size = 0,
    raw = ''
  while (reader) {
    const { value, done } = await reader.read()
    if (done) break
    size += value.length
    if (size > 1024 * 1024) throw new Problem(413, '请求过大')
    raw += decoder.decode(value, { stream: true })
  }
  if (!size && !new URL(request.url).pathname.startsWith('/webhook/')) return {}
  let data
  try {
    data = JSON.parse(raw + decoder.decode())
  } catch {
    throw new Problem(400, '请求无效')
  }
  if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Problem(400, '请求无效')
  return data
}
