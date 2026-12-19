import { ref } from 'vue'

interface WebApp {
  initData: string
  initDataUnsafe: {user?: {id: number}; start_param?: string}
  colorScheme: 'dark' | 'light'
  ready(): void
  expand(): void
  onEvent(name: string, handler: () => void): void
  BackButton: {show(): void; hide(): void; onClick(handler: () => void): void; offClick(handler: () => void): void}
  MainButton: {setText(text: string): void; show(): void; hide(): void; onClick(handler: () => void): void; offClick(handler: () => void): void}
  HapticFeedback: {notificationOccurred(type: 'success' | 'error'): void}
  openTelegramLink(url: string): void
  openLink(url: string): void
}
declare global {interface Window {Telegram?: {WebApp?: WebApp}; onTelegramAuth?: (data: Record<string, unknown>) => void}}
export const webApp = () => window.Telegram?.WebApp
export const isTMA = ref(false)
export const dark = ref(localStorage.getItem('bf-theme') === 'dark')
export function setTheme(value: boolean) {
  dark.value = value
  document.documentElement.classList.toggle('dark', value)
  localStorage.setItem('bf-theme', value ? 'dark' : 'light')
}
export async function initializeTma() {
  // Async SDK loading keeps the normal web console usable if Telegram is unreachable.
  const hasTelegramLaunchData = location.search.includes('tgWebAppData=') || location.hash.includes('tgWebAppData=')
  if (hasTelegramLaunchData && !webApp()) {
    await new Promise<void>(resolve => {
      let attempts = 0
      const timer = setInterval(() => {if (webApp() || ++attempts >= 30) {clearInterval(timer); resolve()}}, 100)
    })
  }
  isTMA.value = Boolean(webApp()?.initData?.length)
  if (isTMA.value) {
    webApp()!.ready()
    webApp()!.expand()
    const sync = () => setTheme(webApp()!.colorScheme === 'dark')
    sync()
    webApp()!.onEvent('themeChanged', sync)
  } else setTheme(dark.value)
}
export function inviteCode() {
  const param = webApp()?.initDataUnsafe.start_param
  return new URLSearchParams(location.search).get('invite') || (param?.startsWith('inv_') ? param.slice(4) : '')
}
export function telegramLink(url: string) {
  if (isTMA.value) webApp()?.openTelegramLink(url)
  else window.open(url, '_blank', 'noopener,noreferrer')
}
