<script setup lang="ts">
import { ref, watchEffect, onBeforeUnmount } from 'vue'
import {
  Chart,
  LineController,
  LineElement,
  PointElement,
  CategoryScale,
  LinearScale,
  Filler,
  Legend,
  Tooltip,
} from 'chart.js'
import { dark } from '../env/tma'
import { duration } from '../composables/motion'
import type { Stats, Bot } from '../types'
Chart.register(LineController, LineElement, PointElement, CategoryScale, LinearScale, Filler, Legend, Tooltip)
const props = defineProps<{ daily: Stats['daily']; bots?: Bot[] }>()
const scope = defineModel<string>('scope', { default: 'all' })
const canvas = ref<HTMLCanvasElement>()
let chart: Chart<'line'> | undefined
let previous: Stats['daily'] | undefined
watchEffect(
  () => {
    if (!canvas.value) return
    const days = props.daily
    const labels = days.map((d) => d.day.slice(5).replace('-', '/'))
    const received = days.map((d) => d.incoming)
    const replied = days.map((d) => d.outgoing)
    const blocked = days.map((d) => d.blocked ?? 0)
    const animate = previous !== props.daily
    previous = props.daily
    chart?.destroy()
    const gridColor = dark.value ? 'rgba(148,163,184,0.12)' : 'rgba(148,163,184,0.2)'
    const textColor = dark.value ? '#94a3b8' : '#64748b'

    chart = new Chart(canvas.value, {
      type: 'line',
      data: {
        labels,
        datasets: [
          {
            label: '收到消息',
            data: received,
            borderColor: '#0088CC',
            backgroundColor: 'rgba(0, 136, 204, 0.12)',
            fill: true,
            tension: 0.35,
            borderWidth: 2.5,
            pointRadius: 3,
          },
          {
            label: '已回复',
            data: replied,
            borderColor: '#10b981',
            backgroundColor: 'transparent',
            tension: 0.35,
            borderWidth: 2,
            pointRadius: 3,
          },
          {
            label: '拦截广告',
            data: blocked,
            borderColor: '#f43f5e',
            backgroundColor: 'transparent',
            borderDash: [4, 4],
            tension: 0.35,
            borderWidth: 2,
            pointRadius: 3,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: animate ? { duration: duration(760), easing: 'easeOutQuart' } : false,
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: {
            position: 'bottom',
            labels: { color: textColor, boxWidth: 10, usePointStyle: true, padding: 16, font: { size: 12 } },
          },
        },
        scales: {
          x: { grid: { display: false }, ticks: { color: textColor, font: { size: 11 } } },
          y: { beginAtZero: true, grid: { color: gridColor }, ticks: { color: textColor, font: { size: 11 } } },
        },
      },
    })
  },
  { flush: 'post' },
)
onBeforeUnmount(() => chart?.destroy())
</script>
<template>
  <div
    class="bg-white dark:bg-slate-900 rounded-2xl p-5 border border-slate-200/80 dark:border-slate-800 shadow-2xs flex flex-col"
  >
    <div class="flex flex-wrap items-center justify-between gap-3 mb-4">
      <div>
        <h2 class="text-sm font-bold text-slate-900 dark:text-white">消息转发与拦截趋势 (MessageTrend)</h2>
        <p class="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
          近 {{ bots ? 7 : 14 }} 日访客消息、管理员回复与拦截箱留存统计
        </p>
      </div>
      <select
        v-if="bots?.length"
        v-model="scope"
        aria-label="统计范围"
        class="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 px-2.5 py-1.5 text-slate-700 dark:text-slate-200 focus:outline-none focus:ring-2 focus:ring-tg-500"
      >
        <option value="all">全部托管机器人</option>
        <option v-for="b in bots" :key="b.id" :value="String(b.id)">
          {{ b.tg_bot_name }} (@{{ b.tg_bot_username }})
        </option>
      </select>
    </div>
    <div class="relative h-72 w-full">
      <canvas ref="canvas" role="img" aria-label="消息趋势"></canvas>
    </div>
  </div>
</template>
