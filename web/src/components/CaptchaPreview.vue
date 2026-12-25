<script setup lang="ts">
import { computed, ref, onUnmounted } from 'vue'
import { ShieldCheck, X } from 'lucide-vue-next'
import ConsoleModal from './ConsoleModal.vue'
defineEmits<{ close: [] }>()
const position = ref(12)
const attempts = ref(3)
const passed = ref(false)
const left = ref(300)
const deadline = Date.now() + 300000
const time = computed(() =>
  [Math.floor(left.value / 60), left.value % 60].map((x) => String(x).padStart(2, '0')).join(':'),
)
const timer = setInterval(() => {
  if (!passed.value) left.value = Math.max(0, Math.ceil((deadline - Date.now()) / 1000))
}, 1000)
onUnmounted(() => clearInterval(timer))
function verify() {
  if (Math.abs(position.value - 78) <= 6) passed.value = true
  else attempts.value--
}
</script>
<template>
  <ConsoleModal compact label="人机验证 H5 预览" v-slot="{ dismiss }" @close="$emit('close')">
    <div class="px-4 py-3 bg-slate-900 text-white flex items-center justify-between text-xs">
      <span class="font-semibold flex items-center gap-1.5"
        ><ShieldCheck class="w-4 h-4 text-tg-400" /> 人机验证 H5 预览</span
      >
      <div class="flex items-center gap-3">
        <span id="cap-timer" class="font-mono text-amber-300">{{ time }}</span>
        <button type="button" aria-label="关闭验证预览" @click="dismiss" class="text-slate-400 hover:text-white">
          <X class="w-4 h-4" />
        </button>
      </div>
    </div>
    <div class="p-5 space-y-4">
      <div class="flex items-center justify-between text-xs">
        <span class="font-bold text-slate-900 dark:text-white">自托管滑块验证</span>
        <span class="text-slate-400"
          >剩余尝试: <strong id="cap-attempts" class="text-slate-700 dark:text-slate-200">{{ attempts }}</strong> /
          3</span
        >
      </div>
      <div class="p-4 rounded-xl bg-slate-100 dark:bg-slate-800 text-center space-y-2">
        <div class="text-xs text-slate-600 dark:text-slate-300">
          请将滑块拖动至目标刻度 <strong class="text-tg-600 font-mono">78%</strong> 处（允许 ±6% 误差）
        </div>
        <div class="relative pt-2">
          <input
            id="cap-slider-input"
            type="range"
            min="0"
            max="100"
            v-model.number="position"
            aria-label="预览滑块"
            class="w-full accent-tg-600"
          />
          <div class="flex justify-between text-[10px] font-mono text-slate-400 mt-1">
            <span>0%</span>
            <span id="cap-slider-cur" class="text-tg-600 font-bold">当前 {{ position }}%</span>
            <span>100%</span>
          </div>
        </div>
      </div>
      <button
        type="button"
        :disabled="passed || !attempts || !left"
        @click="verify"
        class="w-full py-2.5 rounded-xl bg-tg-600 hover:bg-tg-700 text-white text-xs font-semibold transition"
      >
        {{
          passed
            ? '验证成功'
            : !left
              ? '已超时'
              : !attempts
                ? '次数已用尽'
                : attempts === 3
                  ? '提交验证'
                  : '请调整位置后重试'
        }}
      </button>
    </div>
  </ConsoleModal>
</template>
