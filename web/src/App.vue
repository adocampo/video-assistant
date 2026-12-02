<template>
  <v-app>
    <router-view />
  </v-app>
</template>

<style>
/* Estilo MA: botones en minúsculas (solo la primera letra) y radio 8px
   (shadcn rounded-md con --radius .625rem); los de icono siguen circulares */
.v-btn {
  text-transform: none !important;
  letter-spacing: normal !important;
}
.v-btn:not(.v-btn--icon):not(.v-btn--icon-round) {
  border-radius: 8px !important;
}

/* Dos únicos estados: habilitado (color del tema) y apagado (sin clic) */
.v-btn:disabled {
  opacity: 1 !important;
  pointer-events: none;
  background: rgba(var(--v-theme-primary), 0.25) !important;
  color: rgba(var(--v-theme-on-surface), 0.4) !important;
  box-shadow: none !important;
}

/* popups de la barra: en pantallas estrechas el ancho fijo no cabe */
.vass-popup { max-width: calc(100vw - 16px) !important; }
/* los diálogos también: 860px no cabe en un móvil */
.v-dialog .vass-dialog-fluid > .v-card { max-width: calc(100vw - 16px); margin: 8px; }

/* Diálogos estilo MA: fondo de la página desenfocado detrás.
   Ojo: el scrim de Vuetify trae opacity < 1 y Firefox entonces ignora
   backdrop-filter; hay que forzarlo a 1 con fondo translúcido propio.
   Cubrimos también .v-overlay--dialog por si el orden de clases cambia */
.v-dialog > .v-overlay__scrim,
.v-overlay--dialog > .v-overlay__scrim {
  opacity: 1 !important;
  background: rgba(0, 0, 0, 0.45) !important;
  backdrop-filter: blur(6px);
}

/* popups anclados de la barra (volumen, reproductores): son v-menus con scrim
   propio desenfocado; el contenido se deja transparente (el card pone su fondo) */
.v-overlay:has(.vass-blur-content) > .v-overlay__scrim {
  opacity: 1 !important;
  background: rgba(0, 0, 0, 0.45) !important;
  backdrop-filter: blur(6px);
}
.vass-blur-content {
  background: transparent !important;
  box-shadow: none !important;
  border-radius: 16px !important;
}

/* Textboxes estilo MA (valores extraídos de su CSS real):
   fondo blanco al 5%, foco teñido de primario, radio 10px, borde #3d3d3d,
   altura ~40px */
.v-field {
  border-radius: 10px !important;
}
.v-field--variant-outlined .v-field__outline__start {
  border-radius: 10px 0 0 10px !important;
}
.v-field--variant-outlined .v-field__outline__end {
  border-radius: 0 10px 10px 0 !important;
}
.v-field__field {
  background: rgba(var(--v-theme-on-surface), 0.05) !important;
  border-radius: 10px;
}
.v-field--focused .v-field__field {
  background: rgba(3, 169, 244, 0.08) !important;
}
.v-field--variant-outlined:not(.v-field--focused) .v-field__outline {
  color: #3d3d3d !important;
  --v-field-border-opacity: 1 !important;
}
/* Altura del campo: el hueco vertical vive en el padding del input
   (las variables --v-field-padding-* no aplican con density comfortable) */
.v-field--variant-outlined .v-field__input {
  min-height: 24px !important;
  padding-top: 8px !important;
  padding-bottom: 8px !important;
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

/* Cards estilo MA: #232323 sobre #181818, radius 12, padding simétrico */
.vass-card {
  background: rgb(var(--v-theme-surface)) !important;
  border-radius: 12px !important;
}
.vass-card .v-card-title {
  font-size: 1.05rem;
  font-weight: 600;
  padding: 16px 24px 0;
}
.vass-card .v-card-subtitle {
  font-size: 0.85rem;
  color: #a0a0a0;
  padding: 0 24px 8px;
}
.vass-card .v-card-text {
  padding: 12px 24px 24px;
}
</style>
