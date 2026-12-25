import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api } from '../api/client'
import type { Bot } from '../types'

export const useWorkspace = defineStore('workspace', () => {
  const bots = ref<Bot[]>([])
  const current = ref<number>()
  const busy = ref(false)
  const error = ref('')
  const active = computed(
    () =>
      bots.value.find((b) => b.id === current.value) ??
      bots.value.find((b) => b.panel_only || b.group_id) ??
      bots.value[0],
  )
  const pending = computed(() => bots.value.reduce((n, b) => n + (b.stats?.pending ?? 0), 0))
  let revision = 0
  async function reload() {
    const turn = ++revision
    busy.value = true
    error.value = ''
    try {
      const data = await api<Bot[]>('/api/bots')
      if (turn === revision) bots.value = data
    } catch (e) {
      if (turn === revision) error.value = (e as Error).message
    } finally {
      if (turn === revision) busy.value = false
    }
  }
  function clear() {
    ++revision
    busy.value = false
    bots.value = []
    current.value = undefined
    error.value = ''
  }
  return { bots, current, active, pending, busy, error, reload, clear }
})

export function workspaceUrl(bot?: Bot) {
  if (!bot) return '/bots/new'
  return bot.group_id || bot.panel_only ? '/bots/' + bot.id : '/bots/new?resume=' + bot.id
}
