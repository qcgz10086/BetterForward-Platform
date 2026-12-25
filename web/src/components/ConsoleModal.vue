<script setup lang="ts">
import { ref, onMounted } from 'vue'
const props = defineProps<{ label: string; busy?: boolean; compact?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const visible = ref(true)
const dialog = ref<HTMLDialogElement>()
function dismiss() {
  if (!props.busy) visible.value = false
}
onMounted(() => dialog.value?.showModal())
</script>
<template>
  <Teleport to="body">
    <Transition leave-active-class="leaving" @after-leave="emit('close')">
      <dialog
        v-if="visible"
        ref="dialog"
        :class="{ compact }"
        :aria-label="label"
        @cancel.prevent="dismiss"
        @click.self="dismiss"
      >
        <div><slot :dismiss="dismiss" /></div>
      </dialog>
    </Transition>
  </Teleport>
</template>
<style scoped>
dialog {
  width: min(512px, calc(100% - 32px));
  margin: auto;
  max-height: 90dvh;
  border: 1px solid var(--border);
  border-radius: 16px;
  background: var(--panel);
  color: var(--text);
  padding: 0;
  box-shadow: 0 24px 50px #02061740;
}
dialog.compact {
  max-width: 384px;
}
dialog::backdrop {
  background: #0f172a80;
  backdrop-filter: blur(4px);
}
dialog.leaving[open] {
  animation: modalExit var(--ios-dur-exit) var(--ios-ease-exit) both;
}
dialog.leaving[open]::backdrop {
  animation: backdropFadeOut var(--ios-dur-exit) var(--ios-ease-exit) both;
}
</style>
