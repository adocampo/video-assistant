<script setup>
// The one grid every plugin list wears: 16:9 tiles (thumb with the duration
// in the corner and the live/audio marks, title, sub line) and the
// infinite-scroll sentinel at its foot. The channel grid and the hub sections
// are the same presentation (owner, lot 4) — the narrow list died 17-dic and
// the section view's tall posters die with it: YouTube art is 16:9.
// Pacing belongs to the parent: it stops `more` when the plugin runs out and
// raises `failed` when a page blows up — a failed page retires the auto-loader
// to a manual retry; hammering a plugin that just answered an error is not
// pacing. The client cap (`capLeft`) is for cards that answer everything at
// once (a va-tve program with 859 episodes): the button walks them locally.
import { onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { fmtDuration } from '../lib/plex'

const props = defineProps({
  items: { type: Array, default: () => [] },   // tiles normalized by lib/tiles
  more: Boolean,                    // the plugin promises another page
  loading: Boolean,                 // a page is on its way
  failed: Boolean,                  // last page failed: retry by hand
  capLeft: { type: Number, default: 0 },  // items hidden behind the cap
  capStep: { type: Number, default: 60 },
})
const emit = defineEmits(['tile', 'load-page', 'show-more'])
const { t } = useI18n()

// The grid pages itself (infinite scroll) wherever IntersectionObserver
// exists: no «cargar más» in the way, and the server pages are the
// pagination. Without the observer the buttons stand as the fallback.
const ioOk = typeof IntersectionObserver !== 'undefined'
const sentinel = ref(null)
let io = null
watch(sentinel, (el) => {
  if (io) { io.disconnect(); io = null }
  if (!el) return
  io = new IntersectionObserver(
    (entries) => { if (entries.some((e) => e.isIntersecting)) emit('load-page') },
    { rootMargin: '600px 0px' })
  io.observe(el)
}, { flush: 'post' })
onBeforeUnmount(() => { if (io) io.disconnect() })

// A row taken out of the grid in place (the «Dejar de seguir» on the
// Suscripciones grid): the leaving tile leaves the flow, so it must keep
// its cell's box while it fades — frozen here, while it still stands in
// the grid. The rest slide up into the gap with the house's .15s.
function freezeCell(el) {
  const r = el.getBoundingClientRect()
  const g = el.offsetParent?.getBoundingClientRect?.() || { left: 0, top: 0 }
  el.style.width = `${r.width}px`
  el.style.height = `${r.height}px`
  el.style.left = `${r.left - g.left}px`
  el.style.top = `${r.top - g.top}px`
}
</script>

<template>
  <div>
    <TransitionGroup tag="div" name="tile" class="ep-grid" @before-leave="freezeCell">
      <div v-for="it in items" :key="it.key" class="ep-tile"
           @click="emit('tile', it)">
        <div class="ep-t169">
          <v-img v-if="it.poster" :src="it.poster" cover class="ep-timg" />
          <div v-else class="ep-timg ep-noimg">
            <v-icon size="26" color="#666">mdi-play-box-outline</v-icon>
          </div>
          <span v-if="it.audio_only" class="ep-audio" title="audio">
            <v-icon size="13">mdi-music</v-icon>
          </span>
          <span v-if="it.live" class="ep-live">{{ t('search.live') }}</span>
          <span v-if="it.duration_ms" class="ep-badge">
            {{ fmtDuration(it.duration_ms) }}</span>
          <!-- the resume mark (the merged progress: the plugin's own or VA's,
               the larger wins): the same barrita the Discover row wears, at
               the foot of the thumb — YouTube's own treatment -->
          <div v-if="it.progress > 0" class="ep-prog">
            <div :style="{ width: Math.round(it.progress * 100) + '%' }" />
          </div>
          <!-- per-tile actions the parent offers (e.g. unsubscribe): always
               visible, not on hover — a touch screen has no hover -->
          <div v-if="$slots['tile-actions']" class="ep-t-actions">
            <slot name="tile-actions" :item="it" />
          </div>
        </div>
        <div class="ep-t-title" :title="it.title">{{ it.title }}</div>
        <div v-if="it.sub" class="ep-t-date text-caption
             text-medium-emphasis">{{ it.sub }}</div>
      </div>
    </TransitionGroup>
    <!-- infinite scroll: the foot of the grid asks for the next page -->
    <div v-if="ioOk && more && !failed" ref="sentinel" class="ep-sentinel">
      <v-progress-linear v-if="loading" indeterminate color="primary" />
    </div>
    <div v-if="capLeft > 0" class="text-center mt-2">
      <v-btn variant="text" color="primary" @click="emit('show-more')">
        {{ t('detail.showMoreEps', { n: Math.min(capStep, capLeft),
                                     left: capLeft }) }}
      </v-btn>
    </div>
    <div v-else-if="more && (!ioOk || failed)" class="text-center mt-2">
      <v-btn variant="text" color="primary" :loading="loading"
             @click="emit('load-page')">
        {{ t('detail.loadMoreEps') }}
      </v-btn>
    </div>
  </div>
</template>

<style scoped>
.ep-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
           gap: 20px 16px; margin-top: 10px; position: relative; }
/* a row taken out of the grid (the «Dejar de seguir»): it leaves the flow
   frozen in its cell and fades, while the rest slide up into the gap —
   the house's .15s, same clock as every other transition on a tile */
.tile-move { transition: transform .15s ease; }
.tile-leave-active { position: absolute; transition: opacity .15s ease, transform .15s ease; }
.tile-leave-to { opacity: 0; transform: scale(.92); }
.ep-tile { cursor: pointer; min-width: 0; }
.ep-t169 { position: relative; aspect-ratio: 16 / 9; border-radius: 8px;
           overflow: hidden; background: rgb(var(--v-theme-surface-variant)); }
.ep-timg { width: 100%; height: 100%; }
.ep-noimg { display: flex; align-items: center; justify-content: center; }
.ep-badge { position: absolute; right: 6px; bottom: 6px; background: rgba(0, 0, 0, 0.82);
            color: #fff; font-size: 11.5px; line-height: 1; padding: 3px 5px;
            border-radius: 4px; font-variant-numeric: tabular-nums; }
/* the resume bar at the foot of the thumb: the Discover row's cw-bar worn
   by the tile — same house accent, same quiet height */
.ep-prog { position: absolute; left: 0; right: 0; bottom: 0; height: 4px;
           background: rgba(0, 0, 0, 0.55); }
.ep-prog > div { height: 100%; background: #03a9f4; }
/* audio-only episodes (podcasts on a program card): the music chip the
   narrow list used to wear, now on the tile */
.ep-audio { position: absolute; left: 6px; top: 6px; width: 20px; height: 20px;
            border-radius: 50%; background: rgba(0, 0, 0, 0.72); color: #fff;
            display: flex; align-items: center; justify-content: center; }
/* live rows (a channel that is on air): the red chip the section grid wore */
.ep-live { position: absolute; left: 6px; top: 6px; font-size: 10px;
           font-weight: 700; letter-spacing: 0.06em; background: #c62828;
           color: #fff; padding: 2px 6px; border-radius: 4px; }
.ep-tile:hover .ep-t-title { color: #03a9f4; }
/* per-tile actions ride the thumb's top-right on a dark chip, so they
   read over any artwork */
.ep-t-actions { position: absolute; top: 5px; right: 5px;
  display: flex; gap: 4px; }
.ep-t-title { margin-top: 8px; font-size: 14px; line-height: 1.3;
              display: -webkit-box; -webkit-line-clamp: 2;
              -webkit-box-orient: vertical; overflow: hidden; }
.ep-t-date { margin-top: 2px; }
/* foot of the grid: the invisible strip that triggers the next page */
.ep-sentinel { height: 1px; margin-top: 8px; }
</style>
