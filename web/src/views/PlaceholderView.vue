<script setup>
// Generic "coming in Fx" page: title/text from i18n by key.
import { useI18n } from 'vue-i18n'
defineProps({ k: String })
const { t } = useI18n()
</script>

<template>
  <v-card variant="outlined">
    <v-empty-state
      :icon="$route.meta.icon || 'mdi-hourglass-low-outline'"
      :title="t(`placeholders.${k}.title`)"
      :text="t(`placeholders.${k}.text`)"
      headlining="h6"
    />
  </v-card>
</template>
