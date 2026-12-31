<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Save } from 'lucide-vue-next'
import { api } from '../api/client'
import { useFeedback } from '../composables/feedback'

interface Filters {
  first_link: boolean
  normalize: boolean
  observe_minutes: number
  local_ml: boolean
  ml_threshold: number
}
const props = defineProps<{ botId: number }>()
const path = '/api/bots/' + props.botId + '/inbox/settings'
const { busy, error, run } = useFeedback()
const form = ref<Filters>()
let initial: Filters

function update(save = false) {
  return run(async () => {
    const result = await api<Filters>(path, save ? 'PUT' : 'GET',
      save ? { ...form.value, expected: initial } : undefined)
    const { first_link, normalize, observe_minutes, local_ml, ml_threshold } = result
    initial = { first_link, normalize, observe_minutes, local_ml, ml_threshold }
    form.value = { ...initial }
  }, save ? '本地防广告设置已保存' : '')
}
onMounted(() => update())
</script>

<template>
  <form @submit.prevent="update(true)">
    <p v-if="error" class="notice error" role="alert">
      {{ error }} <button type="button" class="btn small" :disabled="busy" @click="update()">重新读取</button>
    </p>
    <fieldset v-if="form" class="panel stack min-w-0" :disabled="busy">
      <div class="panel-heading">
        <div>
          <h2>本地防广告</h2>
          <p>无需 API 密钥，先于 AI 检查。命中的内容进入收件箱的「拦截箱」，可直接放行。</p>
        </div>
      </div>
      <div class="form-grid">
        <label class="check-field"
          ><input type="checkbox" v-model="form.first_link" />拦截陌生人首条外链</label
        >
        <label class="check-field"
          ><input type="checkbox" v-model="form.normalize" />去除零宽字符、空格及符号后再匹配垃圾词</label
        >
        <label class="field"
          >新访客观察期（分钟）<input
            type="number"
            v-model.number="form.observe_minutes"
            min="0"
            max="10080"
            required
          />
          <small>从首次正常收件起，暂扣链接、@ 提及、转发和媒体。0 表示关闭。</small></label
        >
        <div class="stack">
          <label class="check-field"
            ><input type="checkbox" v-model="form.local_ml" />本地机器学习防广告</label
          >
          <label v-if="form.local_ml" class="field"
            >拦截分数（50–100）<input
              type="number"
              v-model.number="form.ml_threshold"
              min="50"
              max="100"
              required
          /></label>
          <small class="muted">本地朴素贝叶斯模型使用内置样本和最近 200 次人工标注。放行计为正常样本。</small>
        </div>
      </div>
      <div class="row">
        <button class="btn primary" type="submit"><Save :size="15" />保存本地防广告</button>
      </div>
    </fieldset>
  </form>
</template>
