<script setup lang="ts">
import { useRoute } from 'vue-router'
import { isTMA } from '../env/tma'
import WebSidebarLayout from './WebSidebarLayout.vue'
import TmaMobileLayout from './TmaMobileLayout.vue'
const route = useRoute()
</script>
<template><template v-if="route.path === '/login'"><slot /></template><component v-else :is="isTMA ? TmaMobileLayout : WebSidebarLayout"><slot /></component></template>
