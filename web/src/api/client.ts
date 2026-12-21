import { isTMA, webApp, inviteCode } from '../env/tma'

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {super(message)}
  get needsInvite() {return this.status === 428 || this.code === 'INVITE_INVALID'}
}
let renewal: Promise<boolean> | null = null
async function request(path: string, method: string, body?: unknown, retry = true, token = localStorage.getItem('bf-token')): Promise<Response> {
  const headers = new Headers()
  if (token) headers.set('Authorization', 'Bearer ' + token)
  const multipart = body instanceof FormData
  if (body !== undefined && !multipart) headers.set('Content-Type', 'application/json')
  let response: Response
  try {response = await fetch(path, {method, headers, body: body === undefined ? undefined : multipart ? body : JSON.stringify(body)})}
  catch {throw new ApiError(0, '无法连接服务器，请检查网络后重试')}
  const accountRequest = ['/api/auth/me', '/api/auth/profile', '/api/auth/unbind-tg'].includes(path)
  if (response.status === 401 && retry && (accountRequest || !path.startsWith('/api/auth/'))) {
    if (isTMA.value && webApp()?.initData) {
      renewal ??= api('/api/auth/tma', 'POST', {init_data: webApp()!.initData, invite_code: inviteCode()}, false)
        .then(result => {localStorage.setItem('bf-token', result.access_token); return true})
        .catch(() => false).finally(() => {renewal = null})
      if (await renewal) return request(path, method, body, false)
    }
    localStorage.removeItem('bf-token')
    if (location.pathname !== '/login') location.assign('/login')
  }
  if (!response.ok) {
    if (response.headers.get('X-BetterForward-Error') === 'INVITE_INVALID') {
      throw new ApiError(response.status, '邀请码无效、已用完或已过期，请输入新的邀请码。', 'INVITE_INVALID')
    }
    const data = await response.json().catch(() => ({}))
    const detail = data.detail
    throw new ApiError(response.status, typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map((e: any) => e.msg).join('；') : '请求失败，请重试')
  }
  return response
}

export async function api<T = any>(path: string, method = 'GET', body?: unknown, retry = true, token?: string | null): Promise<T> {
  const response = await request(path, method, body, retry, token)
  return response.status === 204 ? undefined as T : response.json()
}

export async function loadPhoto(path: string) {
  return (await request(path, 'GET')).blob()
}

export async function downloadBackup(path: string, password: string): Promise<File> {
  const response = await request(path, 'POST', {password})
  const filename = response.headers.get('Content-Disposition')?.match(/filename="?([\w.-]+\.bfb)/i)?.[1]
  if (!filename) throw new Error('未收到备份文件，请重新下载。')
  return new File([await response.blob()], filename, {type: 'application/octet-stream'})
}
