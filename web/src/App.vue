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

/* Toasts estilo MA: verde menta con texto verde oscuro y barrita de tiempo.
   Se ataca la surface directamente (Vuetify mueve el class prop de sitio) */
.v-snackbar .v-snackbar__surface,
.v-snackbar__surface.va-toast {
  background: #e4f6e8 !important;
  color: #1e7d37 !important;
  border-radius: 8px !important;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4) !important;
  opacity: 1 !important;
  position: relative;
  overflow: hidden;
}
.toast-progress {
  position: absolute;
  left: 0;
  bottom: 0;
  height: 3px;
  width: 100%;
  background: rgba(30, 125, 55, 0.55);
  transform-origin: left;
  animation: toast-progress 3s linear forwards;
}
@keyframes toast-progress {
  from { transform: scaleX(1); }
  to { transform: scaleX(0); }
}
</style>
