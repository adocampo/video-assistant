<script setup>
// The trailer as the hero (owner, 20-dic): ONE header player that every
// ficha wears — the shell's page mode (Plex, plugins) and the TMDB card
// alike, so "the trailer plays here, as the header" means the same thing
// everywhere. The video goes A SANGRE across the whole hero: the embed is a
// 16:9 surface scaled to COVER the frame (cropping what it must, exactly
// like the static backdrop behind it), and the host's gradient keeps
// riding over it so the hero text reads. Fullscreen switches to the plain
// contain fit (correct proportion, no crop, no stretch — the letterbox of
// every player, not the weird box the hero used to make). The overlay
// carries mute (the autoplay-muted start needs a way to speak), fullscreen
// and close; it lives INSIDE the box so it travels into fullscreen with it.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ytEmbed, ytCommand } from '../lib/trailer'

const props = defineProps({
  trailer: { type: Object, required: true },   // {key, name} from TMDB
  muted: { type: Boolean, default: false },    // an autoplay start is muted
  // the sound mode's honest degradation (owner, 20-dic): a direct load/F5
  // can't start audio (the browsers' policy), so the card rolled muted and
  // the overlay INVITES to unmute — the invite dies on the first unmute
  invite: { type: Boolean, default: false },
})
const emit = defineEmits(['close'])
const { t } = useI18n()

const box = ref(null)
const frame = ref(null)
const isMuted = ref(props.muted)
const invited = ref(props.invite)
const isFull = ref(false)
const src = computed(() => ytEmbed(props.trailer?.key, props.muted))

function toggleMute() {
  isMuted.value = !isMuted.value
  if (!isMuted.value) invited.value = false   // the invite did its job
  frame.value?.contentWindow?.postMessage(
    ytCommand(isMuted.value ? 'mute' : 'unMute'), '*')
}
function toggleFullscreen() {
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
  else box.value?.requestFullscreen?.().catch(() => {})
}
function onFsChange() { isFull.value = document.fullscreenElement === box.value }
onMounted(() => document.addEventListener('fullscreenchange', onFsChange))
onUnmounted(() => document.removeEventListener('fullscreenchange', onFsChange))
function close() {
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
  emit('close')
}
</script>

<template>
  <div ref="box" class="hero-trailer">
    <iframe ref="frame" :src="src" :title="trailer?.name || t('detail.trailer')"
            frameborder="0" allow="autoplay; fullscreen; picture-in-picture"
            allowfullscreen />
    <div class="tctrls">
      <div v-if="invite && isMuted" class="tinvite" :title="t('detail.trailerUnmute')"
           @click="toggleMute">
        <v-icon size="16">mdi-volume-off</v-icon>
        <span>{{ t('detail.trailerUnmuteInvite') }}</span>
      </div>
      <div class="tctrl" :title="isMuted ? t('detail.trailerUnmute') : t('detail.trailerMute')"
           @click="toggleMute">
        <v-icon size="20">{{ isMuted ? 'mdi-volume-off' : 'mdi-volume-high' }}</v-icon>
      </div>
      <div class="tctrl" :title="t('detail.trailerFull')" @click="toggleFullscreen">
        <v-icon size="20">{{ isFull ? 'mdi-fullscreen-exit' : 'mdi-fullscreen' }}</v-icon>
      </div>
      <div class="tctrl" :title="t('detail.trailerStop')" @click="close">
        <v-icon size="20">mdi-close</v-icon>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* cover in the hero: the frame is a size container and the embed wears the
   bigger of the two fits, centered — the same object-fit: cover the backdrop
   does, cropping what it must (a 16:9 video in a wide, short hero used to
   sit letterboxed like a box inside the box: dead) */
.hero-trailer { position: absolute; inset: 0; overflow: hidden;
  background: #000; container-type: size; }
/* pointer-events:none (owner, 20-dic: «se sigue viendo el pause»): even with
   controls=0 a click on the embed toggles playback and YouTube flashes its
   center pause — the house overlay is the ONLY surface that takes clicks */
.hero-trailer iframe { position: absolute; top: 50%; left: 50%;
  transform: translate(-50%, -50%); border: 0; display: block;
  pointer-events: none;
  width: max(100cqw, calc(100cqh * 16 / 9));
  height: max(100cqh, calc(100cqw * 9 / 16)); }
/* fullscreen: the plain fit every player wears — the whole screen, the video
   at its own proportion, YouTube's own letterbox when the screen differs */
.hero-trailer:fullscreen { position: fixed; inset: 0; container-type: normal; }
.hero-trailer:fullscreen iframe { top: 0; left: 0; transform: none;
  width: 100%; height: 100%; }
.tctrls { position: absolute; top: 14px; right: 14px; z-index: 3;
  display: flex; align-items: center; gap: 8px; }
/* the sound mode's unmute invite (F5 degradation): a quiet pulsing chip that
   says «there IS sound, this is the browser» — gone on the first unmute */
.tinvite { display: flex; align-items: center; gap: 6px; height: 38px;
  padding: 0 14px; border-radius: 19px; cursor: pointer;
  background: rgba(0, 0, 0, 0.62); color: #fff; font-size: 12.5px;
  border: 1px solid rgba(255, 255, 255, 0.25);
  animation: tinvite-pulse 1.6s ease-in-out infinite; }
.tinvite:hover { background: rgba(3, 169, 244, 0.85); animation: none; }
@keyframes tinvite-pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(3, 169, 244, 0.55); }
  50% { box-shadow: 0 0 0 7px rgba(3, 169, 244, 0); }
}
.tctrl { width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18); transition: background 0.15s; }
.tctrl:hover { background: rgba(0, 0, 0, 0.8); }
</style>
