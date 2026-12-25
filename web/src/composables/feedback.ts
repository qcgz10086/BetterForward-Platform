import { isTMA, webApp } from '../env/tma'
import { ref } from 'vue'
export const toasts = ref<{ id: number; type: 'success' | 'error'; text: string }[]>([])
let nextId = 0
function notify(type: 'success' | 'error', text: string) {
  const id = ++nextId
  toasts.value.push({ id, type, text })
  setTimeout(() => {
    toasts.value = toasts.value.filter((item) => item.id !== id)
  }, 3600)
}

export function useFeedback() {
  const busy = ref(false)
  const error = ref('')

  async function run<T>(action: () => Promise<T>, success = ''): Promise<T | undefined> {
    if (busy.value) return
    busy.value = true
    error.value = ''
    try {
      const result = await action()
      if (success) {
        notify('success', success)
        if (isTMA.value) webApp()?.HapticFeedback?.notificationOccurred('success')
      }
      return result
    } catch (e) {
      error.value = (e as Error).message
      notify('error', error.value)
      if (isTMA.value) webApp()?.HapticFeedback?.notificationOccurred('error')
    } finally {
      busy.value = false
    }
  }
  return { busy, error, run }
}
