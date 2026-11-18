<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { players, stopOn } from '../lib/players'
import {
  webPlayer, attachVideo, togglePlay, seekTo, setVolume, toggleMute, stopWeb,
} from '../lib/webplayer'

const { t } = useI18n()
const videoEl = ref(null)
const expanded = ref(false)

onMounted(() => attachVideo(videoEl.value))
onUnmounted(() => attachVideo(null))
watch(() => webPlayer.active, (a) => { if (!a) expanded.value = false })

function stopAll() {
  const p = players.value.find((x) => x.kind === 'browser')
  if (p) stopOn(p.id)   // stopOn también llama stopWeb para el browser
  else stopWeb()
}

const fmt = (s) => {
  s = Math.max(0, Math.floor(s || 0))
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60
  const mm = String(m).padStart(2, '0'), ss = String(sec).padStart(2, '0')
  return h ? `${h}:${mm}:${ss}` : `${m}:${ss}`
}
const viaLabel = computed(() => ({
  direct: t('play.viaDirect'), proxy: t('play.viaProxy'),
  file: t('play.viaFile'), darr: t('play.viaLive'), remux: t('play.viaRemux'),
}[webPlayer.via] || webPlayer.via))

function onSeekEnd(v) {
  dragging.value = false
  seekTo(Array.isArray(v) ? v[0] : v)
}
// v-slider NO emite 'change' en Vuetify 3 (solo start/end/update) y con
// binding de un solo sentido el pulgar rebota al soltar: v-model local + @end.
// seekPos es local para que el pulgar no salte mientras el proxy reinicia la
// sesión; mientras dura el arrastre sync no debe pisarlo
const seekPos = ref(0)
const dragging = ref(false)
watch(() => [webPlayer.active, webPlayer.currentTime], ([a, t]) => {
  if (a && !dragging.value) seekPos.value = t
})
function onVol(v) { setVolume(Array.isArray(v) ? v[0] : v) }
function onKey(e) {
  if (!webPlayer.active) return
  const tag = e.target.tagName
  if (e.key === ' ' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) {
    e.preventDefault(); togglePlay()
  } else if (e.key === 'Escape') expanded.value = false
}
onMounted(() => window.addEventListener('keydown', onKey))
onUnmounted(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <!-- Teleport fuera de v-main: así el fullscreen escapa de contextos de
       apilamiento/contención del shell y siempre es relativo al viewport -->
  <Teleport to="body">
    <div v-show="webPlayer.active" class="wp-bar" :class="{ 'wp-expanded': expanded }">
      <video ref="videoEl" class="wp-video" playsinline />

      <div class="wp-meta">
        <div class="wp-title text-truncate">{{ webPlayer.title }}</div>
        <div class="wp-sub">
          <span class="wp-chip">{{ viaLabel }}</span>
          <span v-if="webPlayer.error" class="wp-err">{{ t('play.playError') }}</span>
        </div>
      </div>

      <div class="wp-center">
        <v-btn icon variant="text" size="small" @click="togglePlay">
          <v-icon size="24">{{ webPlayer.playing ? 'mdi-pause' : 'mdi-play' }}</v-icon>
        </v-btn>
        <template v-if="webPlayer.seekable">
          <span class="wp-time">{{ fmt(webPlayer.currentTime) }}</span>
          <!-- @end (no update): en proxy cada seek reinicia la sesión
               de transcode, lanzarlo durante el arrastre sería una locura -->
          <v-slider class="wp-seek" :min="0" :max="webPlayer.duration" :step="1"
                    v-model="seekPos" @start="dragging = true" @end="onSeekEnd" />
          <span class="wp-time">{{ fmt(webPlayer.duration) }}</span>
        </template>
        <!-- sin seek pero con duración conocida: contador y barra informativa -->
        <template v-else-if="webPlayer.duration">
          <span class="wp-time">{{ fmt(webPlayer.currentTime) }}</span>
          <v-slider class="wp-seek" :min="0" :max="webPlayer.duration" :step="1"
                    :model-value="webPlayer.currentTime" color="grey" disabled />
          <span class="wp-time">{{ fmt(webPlayer.duration) }}</span>
        </template>
        <span v-else class="wp-live-chip">{{ webPlayer.via === 'darr' ? t('play.live') : t('play.noSeek') }}</span>
        <v-btn icon variant="text" size="small"
               :title="expanded ? t('play.collapse') : t('play.expand')"
               @click="expanded = !expanded">
          <v-icon size="20">{{ expanded ? 'mdi-fullscreen-exit' : 'mdi-fullscreen' }}</v-icon>
        </v-btn>
      </div>

      <div class="wp-right">
        <v-btn icon variant="text" size="small" @click="toggleMute">
          <v-icon size="20">{{ webPlayer.muted || webPlayer.volume === 0 ? 'mdi-volume-off' : 'mdi-volume-high' }}</v-icon>
        </v-btn>
        <v-slider class="wp-vol" :min="0" :max="1" :step="0.05"
                  :model-value="webPlayer.muted ? 0 : webPlayer.volume"
                  @update:model-value="onVol" />
        <span class="wp-chip wp-player">Web</span>
        <v-btn icon variant="text" size="small" :title="t('play.stop')" @click="stopAll()">
          <v-icon size="20">mdi-stop</v-icon>
        </v-btn>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
/* Colapsada: barra de 64px. Expandida: la propia barra es el fullscreen
   (un solo elemento → un solo contexto de apilamiento, sin overlays huérfanos) */
.wp-bar {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 6px 16px;
  height: 64px;
  background: #141414;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  /* por encima del drawer de Vuetify (1520): la barra cruza todo el ancho,
     como en MA, y el mini-player no queda tapado por la sidebar */
  z-index: 1600;
}
.wp-expanded {
  height: 100vh;
  flex-wrap: wrap;
  align-content: flex-start;
  padding: 0 0 6px;
  background: #000;
  border-top: none;
  z-index: 2600;
}
.wp-video {
  width: 108px;
  aspect-ratio: 16 / 9;
  flex: none;
  background: #000;
  border-radius: 6px;
  object-fit: contain;
}
.wp-expanded .wp-video {
  width: 100%;
  flex-basis: 100%;
  height: calc(100vh - 64px);
  aspect-ratio: auto;
  border-radius: 0;
}
.wp-meta { min-width: 0; max-width: 26vw; }
.wp-expanded .wp-meta { padding-left: 16px; }
.wp-title { font-size: 13.5px; }
.wp-sub { display: flex; gap: 8px; align-items: center; font-size: 11.5px; }
.wp-chip {
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.4px;
  color: #9ecbff;
  border: 1px solid rgba(158, 203, 255, 0.35);
  border-radius: 4px;
  padding: 1px 6px;
}
.wp-player { color: #8fd19e; border-color: rgba(143, 209, 158, 0.35); }
.wp-err { color: #e57373; }
.wp-center { flex: 1; display: flex; align-items: center; gap: 8px; min-width: 0; }
.wp-seek { max-width: 420px; }
.wp-vol { width: 84px; }
.wp-time { font-size: 11.5px; color: #a0a0a0; white-space: nowrap; min-width: 38px; text-align: center; }
.wp-live-chip {
  font-size: 10.5px;
  color: #ff8a80;
  border: 1px solid rgba(255, 138, 128, 0.4);
  border-radius: 4px;
  padding: 1px 8px;
  letter-spacing: 1px;
}
.wp-right { display: flex; align-items: center; gap: 6px; }
</style>
