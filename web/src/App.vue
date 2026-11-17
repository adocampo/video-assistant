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

/* Diálogos estilo MA: fondo de la página desenfocado detrás.
   Ojo: el scrim de Vuetify trae opacity < 1 y Firefox entonces ignora
   backdrop-filter; hay que forzarlo a 1 con fondo translúcido propio */
.v-dialog > .v-overlay__scrim {
  opacity: 1 !important;
  background: rgba(0, 0, 0, 0.45) !important;
  backdrop-filter: blur(6px);
}

/* Toasts estilo MA: verde menta con texto verde oscuro. En Vuetify 3.13 la
   caja del snackbar es .v-snackbar__wrapper (no existe __surface) */
.v-snackbar .v-snackbar__wrapper {
  background: #e4f6e8 !important;
  color: #1e7d37 !important;
  border-radius: 8px !important;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4) !important;
}
/* el timer nativo del snackbar, abajo en vez de arriba */
.v-snackbar__timer {
  top: auto !important;
  bottom: 0 !important;
}
</style>
