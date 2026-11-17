<script setup>
defineProps({
  title: String,
  icon: String,
  text: String,
})
</script>

<template>
  <div>
    <h2 class="text-h5 mb-4">{{ title }}</h2>
    <v-card variant="outlined">
      <v-empty-state :icon="icon" :title="title" :text="text" headlining="h6" />
    </v-card>
  </div>
</template>
