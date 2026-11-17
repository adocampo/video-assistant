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

/* Diálogos estilo MA: fondo de la página desenfocado detrás */
.v-dialog > .v-overlay__scrim {
  backdrop-filter: blur(5px);
  background: rgba(0, 0, 0, 0.45);
}

/* Toast estilo MA: verde clarito, auto-cierre */
.va-toast .v-snackbar__surface {
  background: #d8f2dc !important;
  color: #1e4620 !important;
  border-radius: 8px !important;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4) !important;
  opacity: 1 !important;
}
</style>
