<script setup lang="ts">
import ConsoleHeader from './ConsoleHeader.vue'
</script>
<template>
  <div class="tma-shell h-dvh flex flex-col">
    <ConsoleHeader mobile />
    <main class="flex-1 min-h-0 overflow-y-auto custom-scroll p-4">
      <div :key="$route.meta.admin ? 'admin' : $route.path" class="animate-fade"><slot /></div>
    </main>
  </div>
</template>
<style scoped>
.tma-shell {
  padding-top: env(safe-area-inset-top);
  padding-bottom: env(safe-area-inset-bottom);
}
</style>
