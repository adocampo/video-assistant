<script setup>
// Página genérica "llega en Fx": título/texto desde i18n por clave.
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
