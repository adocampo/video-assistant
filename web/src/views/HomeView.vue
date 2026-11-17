<script setup>
import { onMounted, ref } from 'vue'
import { api } from '../lib/api'

const health = ref(null)
const error = ref('')

onMounted(async () => {
  try {
    health.value = await api.get('/api/health')
  } catch (e) {
    error.value = e.message
  }
})
</script>

<template>
  <div>
    <h2 class="text-h5 mb-4">Estado</h2>
    <v-alert v-if="error" type="error" variant="tonal" class="mb-4">
      {{ error }}
    </v-alert>
    <v-row v-if="health">
      <v-col cols="12" sm="6" md="3">
        <v-card variant="tonal">
          <v-card-text>
            <div class="text-overline text-medium-emphasis">Versión</div>
            <div class="text-h6">{{ health.version }}</div>
          </v-card-text>
        </v-card>
      </v-col>
      <v-col cols="12" sm="6" md="3">
        <v-card variant="tonal">
          <v-card-text>
            <div class="text-overline text-medium-emphasis">GPU (NVENC)</div>
            <div class="text-h6">
              <v-icon :color="health.gpu.nvenc ? 'success' : 'warning'"
                      class="mr-1">
                {{ health.gpu.nvenc ? 'mdi-check-circle' : 'mdi-help-circle' }}
              </v-icon>
              {{ health.gpu.nvenc ? 'disponible' : 'CPU (libx264)' }}
            </div>
            <div class="text-caption text-medium-emasing text-truncate">
              {{ health.gpu.note }}
            </div>
          </v-card-text>
        </v-card>
      </v-col>
      <v-col cols="12" sm="6" md="3">
        <v-card variant="tonal">
          <v-card-text>
            <div class="text-overline text-medium-emphasis">Transcodificando</div>
            <div class="text-h6">{{ health.transcode_sessions }} sesión(es)</div>
          </v-card-text>
        </v-card>
      </v-col>
      <v-col cols="12" sm="6" md="3">
        <v-card variant="tonal">
          <v-card-text>
            <div class="text-overline text-medium-emphasis">Home Assistant</div>
            <div class="text-h6">
              <v-icon :color="health.ha.configured ? 'success' : 'grey'"
                      class="mr-1">
                {{ health.ha.configured ? 'mdi-home-check' : 'mdi-home-remove' }}
              </v-icon>
              {{ health.ha.configured ? 'configurado' : 'sin configurar' }}
            </div>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>
    <v-card variant="outlined" class="mt-4">
      <v-card-text>
        <div class="text-subtitle-1 mb-2">
          <v-icon class="mr-2" color="primary">mdi-rocket-launch</v-icon>
          Hoja de ruta
        </div>
        <v-list density="compact" nav>
          <v-list-item>
            <v-list-item-title class="text-success">
              ✅ F0 — esqueleto: auth (local + PAT de HA), API, transcode-proxy integrado
            </v-list-item-title>
          </v-list-item>
          <v-list-item>
            <v-list-item-title>🔜 F1 — Fuentes: Sign in with Plex, librerías → VA</v-list-item-title>
          </v-list-item>
          <v-list-item>
            <v-list-item-title>· F2 — Stream + reproducción en TECHO5</v-list-item-title>
          </v-list-item>
          <v-list-item>
            <v-list-item-title>· F3 — reproductor web + resume points / scrobble</v-list-item-title>
          </v-list-item>
        </v-list>
      </v-card-text>
    </v-card>
  </div>
</template>
