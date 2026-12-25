import { ref, watchEffect } from 'vue'

export const speed = ref(Number(localStorage.getItem('bf-motion')) || 1)
watchEffect(() => {
  document.documentElement.style.setProperty('--motion-scale', String(speed.value))
  localStorage.setItem('bf-motion', String(speed.value))
})
export function duration(ms: number) {
  return matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : Math.round(ms * speed.value)
}
