<script setup lang="ts">
import ConsoleHeader from './ConsoleHeader.vue'
import ConsoleNav from './ConsoleNav.vue'
</script>
<template>
  <div class="flex h-dvh overflow-hidden">
    <ConsoleNav class="max-lg:hidden" />
    <div class="flex-1 flex flex-col min-w-0">
      <ConsoleHeader />
      <main class="flex-1 min-h-0 overflow-y-auto custom-scroll p-4 sm:p-6">
        <div :key="$route.meta.admin ? 'admin' : $route.path" class="max-w-7xl mx-auto animate-fade"><slot /></div>
      </main>
    </div>
  </div>
</template>
