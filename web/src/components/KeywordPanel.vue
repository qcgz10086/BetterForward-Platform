<script setup lang="ts">
import {onMounted, ref, computed} from 'vue'
import {X} from 'lucide-vue-next'
import {api} from '../api/client'
import {useFeedback} from '../composables/feedback'

const props = defineProps<{botId: number}>()
const path = '/api/bots/' + props.botId + '/spam-keywords'
const {busy, error, run} = useFeedback()
const keywords = ref<string[]>()
const input = ref('')
const selected = ref(new Set<string>())
const removing = ref<string[]>([])
const allSelected = computed(() => !!keywords.value?.length && keywords.value.every(word => selected.value.has(word)))
function toggleAll() {
  selected.value = new Set(allSelected.value ? [] : keywords.value)
}
function resetSelection() {
  removing.value = []
  selected.value.clear()
}

function load() {
  return run(async () => {
    keywords.value = await api<string[]>(path)
    resetSelection()
  })
}
function add() {
  if (!input.value.trim()) return
  return run(async () => {
    keywords.value = await api<string[]>(path, 'POST', {keywords: input.value})
    resetSelection()
    input.value = ''
  }, '垃圾词已更新')
}
function remove(words: string[]) {
  if (!words.length) return
  return run(async () => {
    // 只删除确认时列出的词，保留其他页面随后新增的词。
    for (let i = 0; i < words.length; i += 5000) {
      const batch = words.slice(i, i + 5000)
      keywords.value = await api<string[]>(path, 'DELETE', {keywords: batch})
      for (const word of batch) selected.value.delete(word)
      if (removing.value.length) removing.value = words.slice(i + batch.length)
    }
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
    <div v-if="removing.length" class="notice row wrap mb" role="alert">
      <span>确认删除这 {{ removing.length }} 个垃圾词？删除后无法撤销。</span>
      <button type="button" class="btn small" :disabled="busy" @click="removing = []">取消</button>
      <button type="button" class="btn small danger" :disabled="busy" @click="remove(removing)">确认删除</button>
    </div>
    <div v-else-if="keywords?.length" class="row wrap mb">
      <label class="check-field">
        <input type="checkbox" :checked="allSelected" :indeterminate="selected.size > 0 && !allSelected"
          :disabled="busy" @change="toggleAll" />全选（{{ selected.size }}/{{ keywords.length }}）
      </label>
      <button type="button" class="btn small danger" :disabled="busy || !selected.size"
        @click="removing = [...selected]">删除所选</button>
      <button type="button" class="btn small danger" :disabled="busy" @click="removing = [...keywords]">清空全部</button>
    </div>
    <div class="chips mb">
      <span v-for="word in keywords" :key="word" class="chip" :class="{ chosen: selected.has(word) }">
        <label class="inline-flex items-center gap-1 cursor-pointer min-w-0">
          <input type="checkbox" v-model="selected" :value="word" :disabled="busy || !!removing.length" />
          <span>{{ word }}</span>
        </label>
        <button type="button" class="icon-btn" :aria-label="'移除 ' + word" :disabled="busy || !!removing.length" @click="remove([word])">
          <X :size="13" />
        </button>
      </span>
    </div>
    <form class="row" @submit.prevent="add">
      <textarea v-model="input" class="search-input" aria-label="新增垃圾词" placeholder="输入词语或多行词语" :disabled="busy" />
      <button class="btn" :disabled="busy || !!removing.length || !keywords || !input.trim()">添加</button>
    </form>
  </section>
</template>

<style scoped>
.chip {max-width: 100%; overflow-wrap: anywhere}
.chip.chosen {box-shadow: inset 0 0 0 1px var(--accent)}
.search-input {min-width: 0}
</style>
