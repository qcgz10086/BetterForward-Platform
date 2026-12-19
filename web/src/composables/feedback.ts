import { ref } from 'vue'
import { useMessage } from 'naive-ui'
import { isTMA, webApp } from '../env/tma'

export function useFeedback() {
  const busy = ref(false)
  const error = ref('')
  const message = useMessage()
  async function run<T>(action: () => Promise<T>, success = ''): Promise<T | undefined> {
    if (busy.value) return
    busy.value = true; error.value = ''
    try {
      const result = await action()
      if (success) {message.success(success); if (isTMA.value) webApp()?.HapticFeedback.notificationOccurred('success')}
      return result
    } catch (e) {error.value = (e as Error).message; message.error(error.value); if (isTMA.value) webApp()?.HapticFeedback.notificationOccurred('error')}
    finally {busy.value = false}
  }
  return {busy, error, run}
}
