<script setup>
// Popup de volumen de la barra: se usa dentro de v-menus anclados al icono
// (barra colapsada y controles de pantalla completa).
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { webPlayer, setVolume, toggleMute } from '../lib/webplayer'

const props = defineProps({ web: Boolean, playerName: String })
const { t } = useI18n()
const pct = computed(() => Math.round((webPlayer.muted ? 0 : webPlayer.volume) * 100))
const icon = computed(() =>
  !props.web || webPlayer.muted || webPlayer.volume === 0
    ? 'mdi-volume-off' : 'mdi-volume-high')
function onVol(v) { setVolume(Array.isArray(v) ? v[0] : v) }
</script>

<template>
  <v-card variant="flat" color="#262626" width="380">
    <div class="vol-handle" />
    <div class="px-5 pb-5 pt-1">
      <div class="text-h6">{{ t('play.volume') }}</div>
      <div class="vol-sub">{{ playerName }}</div>
      <v-divider class="my-3" />
      <div class="d-flex align-center" style="gap: 12px">
        <v-btn icon variant="text" :disabled="!web" @click="toggleMute">
          <v-icon size="22">{{ icon }}</v-icon>
        </v-btn>
        <v-slider hide-details class="flex-grow-1" :min="0" :max="1" :step="0.05"
                  :model-value="webPlayer.muted ? 0 : webPlayer.volume"
                  :disabled="!web" @update:model-value="onVol" />
        <span class="vol-pct">{{ web ? pct : '—' }}</span>
      </div>
      <div v-if="!web" class="vol-sub mt-2">{{ t('play.volOnDevice') }}</div>
    </div>
  </v-card>
</template>

<style scoped>
.vol-handle {
  width: 40px;
  height: 4px;
  border-radius: 2px;
  background: rgba(255, 255, 255, 0.25);
  margin: 10px auto 14px;
}
.vol-sub { font-size: 13px; color: #a0a0a0; }
.vol-pct { font-size: 13px; color: #d8d8d8; min-width: 28px; text-align: right; }
</style>
