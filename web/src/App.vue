<template>
  <v-app>
    <router-view />
  </v-app>
</template>

<style>
/* Estilo MA: botones en minúsculas (solo la primera letra) */
.v-btn {
  text-transform: none !important;
  letter-spacing: normal !important;
}

/* Dos únicos estados: habilitado (color del tema) y apagado (sin clic) */
.v-btn:disabled {
  opacity: 1 !important;
  pointer-events: none;
  background: rgba(var(--v-theme-primary), 0.25) !important;
  color: rgba(255, 255, 255, 0.4) !important;
  box-shadow: none !important;
}
</style>
