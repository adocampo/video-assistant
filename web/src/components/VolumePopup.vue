<script setup>
// Popup de volumen de la barra: se usa dentro de v-menus anclados al icono
// (barra colapsada y controles de pantalla completa). Con el reproductor Web
// manda al <video>; con externos que tienen volume_entity (el Show) envía
// media_player.volume_set a HA al soltar el slider (no en cada píxel).
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { webPlayer, setVolume, toggleMute } from '../lib/webplayer'
import { setVolOn } from '../lib/players'

const props = defineProps({ web: Boolean, playerName: String, now: Object })
const { t } = useI18n()
const pct = computed(() => Math.round((webPlayer.muted ? 0 : webPlayer.volume) * 100))
const extVol = computed(() => props.now?.volume ?? null)
const hasVol = computed(() =>
  props.web || (!!props.now?.supports_volume && extVol.value !== null))
const shownPct = computed(() =>
  props.web ? pct.value : (extVol.value === null ? null : Math.round(extVol.value * 100)))
const icon = computed(() => {
  const v = props.web ? (webPlayer.muted ? 0 : webPlayer.volume) : extVol.value
  return !v ? 'mdi-volume-off' : 'mdi-volume-high'
})
// slider local: mientras se arrastra, el polling de now_playing no debe
// pisarlo; al soltar viaja a HA (externos) o al <video> (web, en vivo)
const slide = ref(0)
const dragging = ref(false)
watch(() => props.web ? webPlayer.volume : (extVol.value ?? 0), (v) => {
  if (!dragging.value) slide.value = v || 0
}, { immediate: true })
function onSlide(v) {
  const x = Array.isArray(v) ? v[0] : v
  slide.value = x
  if (props.web) setVolume(x)   // el <video> aguanta cada píxel
}
function onSlideEnd() {
  dragging.value = false
  if (!props.web && props.now?.supports_volume) setVolOn(props.now.id, slide.value)
}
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
                  v-model="slide" :disabled="!hasVol"
                  @start="dragging = true" @update:model-value="onSlide" @end="onSlideEnd" />
        <span class="vol-pct">{{ shownPct === null ? '—' : shownPct }}</span>
      </div>
      <div v-if="!hasVol" class="vol-sub mt-2">{{ t('play.volOnDevice') }}</div>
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
