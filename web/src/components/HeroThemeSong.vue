<script setup>
// The theme song as the hero's voice (owner, 21-dic): the static backdrop
// stays — the card doesn't get a video, it gets its tune. The 30-second
// preview the core found on iTunes plays ONCE (no loop: a tune that loops
// is an annoyance), and the overlay is the trailer's own language — mute
// and close — plus a music-note chip that says what's playing.
// Autoplay policy, the same honest degradation as the trailer (owner, 21-dic:
// «la sintonía debe sonar sola»): opening a card is a user gesture, so after
// a click the browsers let the tune out — play() is attempted DIRECTLY,
// audible. Only when the promise is refused (a direct load/F5, or a stricter
// browser) does the tune roll MUTED with a pulsing invite: a press starts
// the sound. The tune ending by itself is not a close: it had its say and
// leaves the quiet backdrop (the parent decides what the default state is).
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
  song: { type: Object, required: true },   // {url, title, artist} from iTunes
  muted: { type: Boolean, default: false }, // an autoplay start the policy mutes
  // the invite to unmute (the sound was asked for but the browsers won't let
  // it out without a press): dies on the first unmute
  invite: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'ended'])
const { t } = useI18n()

const audio = ref(null)
let el = null                    // the element, held past the ref's death
const isMuted = ref(props.muted)
const invited = ref(props.invite)
const blocked = ref(false)     // even the muted start was refused: press to try

function play(muted) {
  const a = audio.value
  if (!a) return Promise.reject(new Error('no audio'))
  a.muted = muted
  return a.play()
}
function tryPlay() {
  play(isMuted.value).then(
    () => { blocked.value = false },
    () => {
      if (!isMuted.value) {
        // the browsers refused the sound (F5, or a policy stricter than the
        // gesture check): roll muted with the invite instead of dying quiet
        isMuted.value = true
        invited.value = true
        play(true).then(
          () => { blocked.value = false },
          () => { blocked.value = true })
      } else blocked.value = true
    })
}
// a press on the invite: the gesture is what the browsers were waiting for
function acceptInvite() {
  invited.value = false
  isMuted.value = false
  play(false).then(
    () => { blocked.value = false },
    () => { blocked.value = true })
}
function toggleMute() {
  isMuted.value = !isMuted.value
  if (audio.value) audio.value.muted = isMuted.value
}
function onEnded() {
  emit('ended')      // the tune had its say: back to the quiet backdrop
}
function close() {
  audio.value?.pause?.()
  emit('close')
}
onMounted(() => {
  el = audio.value
  tryPlay()
})
// pause BEFORE the unmount: by onUnmounted Vue has already nulled the ref,
// and a detached <audio> keeps singing (owner, 2-ene: «sigue sonando la
// música al poner el vídeo» — the web player's silence call unmounted the
// hero theme, and the ghost tune outlived the element)
onBeforeUnmount(() => {
  if (!el) return
  el.pause()
  el.removeAttribute('src')   // drop the stream for good (src='' would
  el.load()                   // reload the page as media in some browsers)
  el = null
})
</script>

<template>
  <div class="hero-theme">
    <audio ref="audio" :src="song.url" preload="auto" @ended="onEnded" />
    <div class="tctrls">
      <!-- the sound is in the browser's chokehold (F5, or the muted start):
           a pulsing chip, a press lets the tune out -->
      <div v-if="blocked || (invited && isMuted)" class="tchip tchip-invite"
           @click="acceptInvite">
        <v-icon size="16">mdi-play</v-icon>
        <span>{{ t('detail.themeBlocked') }}</span>
      </div>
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
/* the browsers chokehold on the sound: the invite pulses until a press
   lets the tune out */
.tchip-invite { cursor: pointer;
  animation: tchip-pulse 1.6s ease-in-out infinite; }
.tchip-invite:hover { background: rgba(3, 169, 244, 0.85); animation: none; }
@keyframes tchip-pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(3, 169, 244, 0.55); }
  50% { box-shadow: 0 0 0 7px rgba(3, 169, 244, 0); }
}
</style>
