<script setup lang="ts">
import { CircleCheck, CircleX } from 'lucide-vue-next'
import { toasts } from './composables/feedback'
import AdaptiveShell from './layouts/AdaptiveShell.vue'
</script>
<template>
  <AdaptiveShell>
    <RouterView :key="$route.name === 'bot-detail' ? $route.path : $route.fullPath" />
  </AdaptiveShell>
  <TransitionGroup
    tag="div"
    enter-active-class="animate-toast"
    leave-active-class="toast-out"
    aria-live="polite"
    class="fixed bottom-5 right-4 sm:right-5 z-50 flex flex-col gap-2 pointer-events-none max-w-sm w-[calc(100%-2rem)]"
  >
    <div
      v-for="item in toasts"
      :key="item.id"
      class="flex items-center gap-2.5 px-4 py-3 rounded-xl shadow-lg text-xs font-medium text-white"
      :class="item.type === 'success' ? 'bg-emerald-600' : 'bg-rose-600'"
    >
      <component :is="item.type === 'success' ? CircleCheck : CircleX" :size="16" class="shrink-0" />
      <span class="wrap-anywhere">{{ item.text }}</span>
    </div>
  </TransitionGroup>
</template>
