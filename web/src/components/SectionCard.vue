<script setup>
// Tarjeta de sección para los ajustes: look de «Fuentes de vídeo» (fondo
// #232323, título con badge de color). Las vistas meten en el default slot
// v-list-items o filas sueltas; en #actions, los botones de cabecera.
// OJO: la cabecera es un div propio a propósito — v-card-title de Vuetify
// trae white-space:nowrap + overflow:hidden y recorta en vertical cuanto
// mete dos líneas (título + descripción) o un avatar algo alto.
defineProps({
  icon: String,
  color: { type: String, default: '#2979ff' },
  title: String,
  desc: String,
})
</script>

<template>
  <v-card class="vass-card" variant="flat">
    <div class="sec-head">
      <v-avatar :color="color" rounded="lg" size="36" style="flex: none">
        <v-icon color="white" size="20">{{ icon }}</v-icon>
      </v-avatar>
      <div style="min-width: 0; flex: 1">
        <div class="text-subtitle-1">{{ title }}</div>
        <div v-if="desc" class="text-caption text-medium-emphasis">{{ desc }}</div>
      </div>
      <slot name="actions" />
    </div>
    <v-card-text>
      <slot />
    </v-card-text>
  </v-card>
</template>

<style scoped>
.sec-head {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 16px 24px 4px;
}
</style>
