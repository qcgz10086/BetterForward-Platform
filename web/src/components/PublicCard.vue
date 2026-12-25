<script setup lang="ts">
import { computed } from 'vue'
import { Clock, Send } from 'lucide-vue-next'
import StatusBadge from './StatusBadge.vue'
const props = defineProps<{
  name: string
  username: string
  page: { presence: string; color: string; introduction: string; hours: string; button: string; title?: string }
}>()
const colors: Record<string, string> = { teal: '#0f766e', blue: '#0088cc', violet: '#7c3aed', rose: '#e11d48' }
const color = computed(() => colors[props.page.color] || colors.blue)
</script>
<template>
  <div
    class="rounded-2xl overflow-hidden border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 shadow-sm text-left wrap-anywhere"
  >
    <div
      class="h-24 p-4 flex items-end justify-between"
      :style="{ background: 'linear-gradient(135deg,' + color + ', #0f172a)' }"
    >
      <div
        class="size-14 rounded-2xl bg-white dark:bg-slate-900 shadow-md grid place-items-center text-lg font-extrabold"
        :style="{ color }"
      >
        {{ Array.from(name)[0] }}
      </div>
      <StatusBadge :status="page.presence" />
    </div>
    <div class="p-5 space-y-3">
      <div>
        <h4 class="text-base font-bold">{{ page.title || name }}</h4>
        <div class="text-xs font-mono text-slate-400 mt-0.5">@{{ username }}</div>
      </div>
      <p class="text-xs text-slate-600 dark:text-slate-300 leading-relaxed whitespace-pre-wrap">
        {{ page.introduction }}
      </p>
      <div
        v-if="page.hours"
        class="p-3 rounded-xl bg-white dark:bg-slate-900 border border-slate-200/70 dark:border-slate-800 flex items-center gap-2 text-xs"
      >
        <Clock :size="16" :style="{ color }" />{{ page.hours }}
      </div>
      <a
        :href="'https://t.me/' + username"
        target="_blank"
        rel="noopener noreferrer"
        class="w-full py-2.5 rounded-xl text-white text-xs font-semibold shadow-sm hover:opacity-95 flex items-center justify-center gap-2"
        :style="{ background: color }"
        ><Send :size="14" />{{ page.button }}</a
      >
    </div>
  </div>
</template>
