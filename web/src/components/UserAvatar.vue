<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({
  user: { type: Object, default: null },
  size: { type: Number, default: 32 },
  circle: Boolean,
})
const broken = ref(false)
const url = computed(() => props.user?.avatar_url || '')
watch(url, () => { broken.value = false })
</script>

<template>
  <div class="va-avatar" :class="{ circle }"
       :style="{ width: size + 'px', height: size + 'px' }">
    <img v-if="url && !broken" :src="url" alt="" @error="broken = true">
    <v-icon v-else :size="Math.round(size * 0.62)">mdi-account</v-icon>
  </div>
</template>

<style scoped>
.va-avatar {
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-primary));
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  flex: none;
}
.va-avatar.circle { border-radius: 50%; }
.va-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
</style>
