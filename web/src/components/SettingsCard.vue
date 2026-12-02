<script setup>
defineProps({
  icon: String,
  color: { type: String, default: '#1E9AEF' },
  title: String,
  desc: String,
  to: String,
})
</script>

<template>
  <v-card :to="to" variant="flat" rounded="lg"
          class="vass-settings-card d-flex align-center pa-4">
    <div class="vass-icon d-flex align-center justify-center rounded-lg mr-4"
         :style="{ background: color }">
      <v-icon color="white" size="24">{{ icon }}</v-icon>
    </div>
    <div class="flex-grow-1" style="min-width: 0">
      <div class="text-subtitle-2">{{ title }}</div>
      <div class="text-caption text-medium-emphasis">{{ desc }}</div>
    </div>
    <v-icon color="grey" icon="mdi-chevron-right" />
  </v-card>
</template>

<style scoped>
.vass-settings-card {
  background: rgb(var(--v-theme-surface));
  min-height: 86px;
  cursor: pointer;
}
.vass-settings-card:hover {
  background: rgba(var(--v-theme-on-surface), 0.12);
}
.vass-icon {
  width: 44px;
  height: 44px;
  flex: none;
}
</style>
