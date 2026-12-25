<script setup lang="ts">
const personal = defineModel<{ nickname: string; bio: string; color: string }>({ required: true })
</script>
<template>
  <label class="field">昵称<input v-model="personal.nickname" maxlength="40" /></label>
  <label class="field">个人介绍<textarea v-model="personal.bio" maxlength="250" /></label>
  <label class="field"
    >主题色<select v-model="personal.color">
      <option value="teal">松绿</option>
      <option value="blue">深蓝</option>
      <option value="violet">紫罗兰</option>
      <option value="rose">玫瑰</option>
    </select></label
  >
</template>
