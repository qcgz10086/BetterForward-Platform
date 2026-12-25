<script setup lang="ts">
defineProps<{ status: string }>()
const labels: Record<string, string> = {
  online: '在线接待',
  busy: '忙碌中',
  offline: '离线中',
  running: '运行中',
  pending_group: '等待绑定',
  stopped: '已暂停',
  error: '需要处理',
  queued: '排队中',
  completed: '已完成',
  cancelled: '已取消',
}
</script>
<template>
  <span class="badge" :class="status"><span class="status-dot"></span>{{ labels[status] || status }}</span>
</template>
