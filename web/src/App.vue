<template>
  <v-app>
    <router-view />
  </v-app>
</template>

<style>
/* MA style: lowercase buttons (only the first letter capitalized) and 8px
   radius (shadcn rounded-md with --radius .625rem); icon buttons stay circular */
.v-btn {
  text-transform: none !important;
  letter-spacing: normal !important;
}
.v-btn:not(.v-btn--icon):not(.v-btn--icon-round) {
  border-radius: 8px !important;
}

/* Only two states: enabled (theme color) and off (no click) */
.v-btn:disabled {
  opacity: 1 !important;
  pointer-events: none;
  background: rgba(var(--v-theme-primary), 0.25) !important;
  color: rgba(var(--v-theme-on-surface), 0.4) !important;
  box-shadow: none !important;
}

/* Bar popups: on narrow screens the fixed width doesn't fit */
.vass-popup { max-width: calc(100vw - 16px) !important; }
/* Dialogs too: 860px doesn't fit on a phone */
.v-dialog .vass-dialog-fluid > .v-card { max-width: calc(100vw - 16px); margin: 8px; }

/* MA-style dialogs: the page behind is blurred out.
   Note: Vuetify's scrim has opacity < 1 and Firefox then ignores
   backdrop-filter; it has to be forced to 1 with its own translucent
   background. We also cover .v-overlay--dialog in case the class order changes */
.v-dialog > .v-overlay__scrim,
.v-overlay--dialog > .v-overlay__scrim {
  opacity: 1 !important;
  background: rgba(0, 0, 0, 0.45) !important;
  backdrop-filter: blur(6px);
}

/* Anchored bar popups (volume, players): v-menus with their own blurred
   scrim; the content is left transparent (the card provides its own background) */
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

/* MA-style textboxes (values taken from their real CSS):
   white 5% background, primary-tinted focus, 10px radius, #3d3d3d border,
   ~40px height */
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
/* Field height: the vertical space lives in the input padding
   (the --v-field-padding-* variables don't apply with density comfortable) */
.v-field--variant-outlined .v-field__input {
  min-height: 24px !important;
  padding-top: 8px !important;
  padding-bottom: 8px !important;
}

/* MA-style toasts: mint green with dark green text. In Vuetify 3.13 the
   snackbar box is .v-snackbar__wrapper (there is no __surface) */
.v-snackbar .v-snackbar__wrapper {
  background: #e4f6e8 !important;
  color: #1e7d37 !important;
  border-radius: 8px !important;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4) !important;
}
/* The native snackbar timer, at the bottom instead of the top */
.v-snackbar__timer {
  top: auto !important;
  bottom: 0 !important;
}

/* MA-style cards: #232323 on #181818, radius 12, symmetric padding */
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
