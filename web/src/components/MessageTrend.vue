<script setup lang="ts">
import {computed, ref} from 'vue'
import type {Stats} from '../types'

const props = defineProps<{daily: Stats['daily']}>()
const max = computed(() => Math.max(1, ...props.daily.flatMap(day => [day.incoming, day.outgoing])))
const selected = ref<number>()
const current = computed(() => props.daily[selected.value ?? (props.daily.length - 1)])
const height = (n: number) => n ? 'max(2px, ' + (n / max.value * 100) + '%)' : '0'
</script>

<template>
  <div class="panel">
    <div class="panel-heading">
      <div><h2>近 14 天消息趋势</h2>
        <p v-if="current" class="row wrap gap-sm">{{ current.day }}
          <span class="received">收到 {{ current.incoming }}</span><span class="sent">回复 {{ current.outgoing }}</span>
        </p>
      </div>
    </div>
    <div class="trend-bars">
      <button v-for="(day, index) in daily" :key="day.day" class="trend-day"
              :aria-pressed="current === day"
              :aria-label="day.day + ' 收到 ' + day.incoming + ' 回复 ' + day.outgoing"
              @focus="selected = index" @click="selected = index">
        <i :style="{height: height(day.incoming)}"></i>
        <i :style="{height: height(day.outgoing)}"></i>
      </button>
    </div>
    <div class="trend-labels"><span>{{ daily[0]?.day }}</span><span>{{ daily.at(-1)?.day }}</span></div>
  </div>
</template>

<style scoped>
.trend-day {min-width: 0; padding: 0}
.trend-day:hover, .trend-day[aria-pressed=true] {outline: 1px solid var(--border); border-radius: 4px}
.trend-day i {min-height: 0}
.received::before, .sent::before {content: ""; display: inline-block; vertical-align: middle; width: 8px; height: 8px; margin-right: 4px; border-radius: 2px; background: var(--accent)}
.sent::before {opacity: .28}
</style>
