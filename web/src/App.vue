<script setup lang="ts">
import { NConfigProvider, NMessageProvider, NDialogProvider, darkTheme, zhCN } from 'naive-ui'
import { dark } from './env/tma'
import AdaptiveShell from './layouts/AdaptiveShell.vue'
</script>
<template>
  <NConfigProvider :theme="dark ? darkTheme : null" :locale="zhCN" :theme-overrides="{common: {primaryColor: '#0f766e', primaryColorHover: '#0d9488', borderRadius: '8px'}}">
    <NMessageProvider><NDialogProvider><AdaptiveShell><RouterView :key="$route.name === 'bot-detail' ? $route.path : $route.fullPath" /></AdaptiveShell></NDialogProvider></NMessageProvider>
  </NConfigProvider>
</template>
