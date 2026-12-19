<script setup lang="ts">
import {onMounted, ref} from 'vue'
import {X} from 'lucide-vue-next'
import {api} from '../api/client'
import {useFeedback} from '../composables/feedback'

const props = defineProps<{botId: number}>()
const path = '/api/bots/' + props.botId + '/spam-keywords'
const {busy, error, run} = useFeedback()
const keywords = ref<string[]>()
const input = ref('')

function load() {
  return run(async () => {keywords.value = await api<string[]>(path)})
}
function add() {
  if (!input.value.trim()) return
  return run(async () => {
    keywords.value = await api<string[]>(path, 'POST', {keywords: input.value})
    input.value = ''
  }, '垃圾词已更新')
}
function remove(word: string) {
  return run(async () => {
    keywords.value = await api<string[]>(path, 'DELETE', {keywords: [word]})
  }, '垃圾词已删除')
}
onMounted(load)
</script>

<template>
  <section class="panel">
    <div class="panel-heading">
      <div><h2>垃圾词</h2><p>一行一个词，最多一次添加 5,000 行。匹配时不区分大小写。</p></div>
      <button v-if="error" class="btn" :disabled="busy" @click="load">重新读取</button>
    </div>
    <p v-if="error" class="notice error mb" role="alert">{{ error }}</p>
    <div class="chips mb">
      <span v-for="word in keywords" :key="word" class="chip">
        {{ word }}
        <button type="button" class="icon-btn" :aria-label="'移除 ' + word" :disabled="busy" @click="remove(word)">
          <X :size="13" />
        </button>
      </span>
    </div>
    <form class="row" @submit.prevent="add">
      <textarea v-model="input" class="search-input" aria-label="新增垃圾词" placeholder="输入词语或多行词语" :disabled="busy" />
      <button class="btn" :disabled="busy || !keywords || !input.trim()">添加</button>
    </form>
  </section>
</template>

<style scoped>
.chip {max-width: 100%; overflow-wrap: anywhere}
.search-input {min-width: 0}
</style>
