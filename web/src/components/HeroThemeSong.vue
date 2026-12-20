<script setup>
// The theme song as the hero's voice (owner, 20-dic): the static backdrop
// stays — the card doesn't get a video, it gets its tune. The 30-second
// preview the core found on iTunes plays ONCE (no loop: a tune that loops
// is an annoyance), and the overlay is the trailer's own language — mute
// and close — plus a music-note chip that says what's playing. Autoplay
// policy, same honest degradation as the sound mode: a card opened by a
// click may start audio; a direct load/F5 may not, play() rejects, and the
// overlay invites the user to press play instead of failing in silence.
import { onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  song: { type: Object, required: true },   // {url, title, artist} from iTunes
})
const emit = defineEmits(['close'])
const { t } = useI18n()

const audio = ref(null)
const isMuted = ref(false)
const blocked = ref(false)     // the browsers said no: waiting for a press

function tryPlay() {
  audio.value?.play?.()?.then(
    () => { blocked.value = false },
    () => { blocked.value = true })   // autoplay refused: invite, don't die
}
function retry() {
  tryPlay()
}
function toggleMute() {
  isMuted.value = !isMuted.value
  if (audio.value) audio.value.muted = isMuted.value
}
function onEnded() {
  emit('close')     // the tune had its say: back to the quiet backdrop
}
function close() {
  audio.value?.pause?.()
  emit('close')
}
onMounted(tryPlay)
onUnmounted(() => audio.value?.pause?.())
</script>

<template>
  <div class="hero-theme">
    <audio ref="audio" :src="song.url" preload="auto" @ended="onEnded" />
    <div class="tctrls">
      <!-- the browsers refused the autoplay (direct load/F5): a pulsing chip,
           a press starts the tune — the hero's text stays readable -->
      <div v-if="blocked" class="tchip tchip-invite" @click="retry">
        <v-icon size="16">mdi-play</v-icon>
        <span>{{ t('detail.themeBlocked') }}</span>
      </div>
      <template v-else>
        <!-- the indicator: the hero says out loud that what sounds is the tune -->
        <div class="tchip" :title="song.artist || ''">
          <v-icon size="16">mdi-music-note</v-icon>
          <span>{{ song.title || t('detail.themeSong') }}</span>
          <span v-if="song.artist" class="tchip-artist">· {{ song.artist }}</span>
        </div>
        <div class="tctrl" :title="isMuted ? t('detail.themeUnmute') : t('detail.themeMute')"
             @click="toggleMute">
          <v-icon size="20">{{ isMuted ? 'mdi-volume-off' : 'mdi-volume-high' }}</v-icon>
        </div>
        <div class="tctrl" :title="t('detail.themeStop')" @click="close">
          <v-icon size="20">mdi-close</v-icon>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
/* the theme wears no surface: the backdrop stays, this is the overlay on it.
   Above the hero's fade (the chip carries its own dark plate); the plate
   itself is click-through, only the controls take clicks */
.hero-theme { position: absolute; inset: 0; z-index: 2; pointer-events: none; }
.tctrls { position: absolute; top: 14px; right: 14px; z-index: 3;
  display: flex; align-items: center; gap: 8px; pointer-events: auto; }
.tctrl { width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18); transition: background 0.15s; }
.tctrl:hover { background: rgba(0, 0, 0, 0.8); }
/* the «suena la sintonía» chip: same family as the trailer's controls */
.tchip { display: flex; align-items: center; gap: 6px; height: 38px;
  padding: 0 14px; border-radius: 19px; max-width: 340px;
  background: rgba(0, 0, 0, 0.62); color: #fff; font-size: 12.5px;
  border: 1px solid rgba(255, 255, 255, 0.25); }
.tchip span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tchip-artist { opacity: 0.75; }
/* the autoplay refused (F5): the invite pulses until a press starts the tune */
.tchip-invite { cursor: pointer;
  animation: tchip-pulse 1.6s ease-in-out infinite; }
.tchip-invite:hover { background: rgba(3, 169, 244, 0.85); animation: none; }
@keyframes tchip-pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(3, 169, 244, 0.55); }
  50% { box-shadow: 0 0 0 7px rgba(3, 169, 244, 0); }
}
</style>
