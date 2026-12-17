<script setup>
// The detail template, one for all sources (Plex, Dispatcharr, files,
// plugins): hero with fanart + poster + title + meta + actions, synopsis,
// cast, details and episode list with pagination. The shell does NOT call
// the API nor know sources: it receives normalized data and places each
// block; what is source-specific enters through slots (slot content is
// compiled at the caller, so its scoped styles travel with it).
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { fmtDuration } from '../lib/plex'
import ProviderBadge from './ProviderBadge.vue'
import CastRow from './CastRow.vue'

const props = defineProps({
  page: Boolean,                    // full-screen (route) or dialog
  open: Boolean,
  loading: Boolean,
  canBack: Boolean,                 // back button in the dialog header
  heroBg: String,                   // fanart/backdrop already resolved ('' = none)
  poster: String,                   // poster already resolved ('' = fallback)
  posterIcon: { type: String, default: 'mdi-filmstrip' },
  // plugin items ride 16:9 thumbnails (a YouTube square isn't a 2:3 poster);
  // the shell widens the frame for them — Plex/TMDB keep theirs
  posterWide: { type: Boolean, default: false },
  // channel cards: the poster is the channel's avatar and rides round
  posterRound: { type: Boolean, default: false },
  title: String,
  provider: String,                 // ProviderBadge badge ('' = none)
  titleChips: { type: Array, default: () => [] },  // [{icon, color, label}]
  metaLine: String,                 // e.g. "2026 · 1h 48m · TP"
  genres: { type: Array, default: () => [] },
  genreAction: { type: Boolean, default: true },   // clickable chips
  summary: String,
  cast: { type: Array, default: () => [] },       // [{name, role?, thumb?}]
  hasActions: Boolean,              // actions slot (play + tracks)
  hasMedia: Boolean,                // technical details slot
  episodes: { type: Array, default: () => [] },   // normalized rows
  epShown: { type: Number, default: 0 },          // pagination; 0 = all
  episodesLabel: { type: String, default: '' },   // «Vídeos» on channels
  epGrid: { type: Boolean, default: false },      // channel cards: tile grid
  epMore: { type: Boolean, default: false },      // the plugin has more pages
  epLoading: { type: Boolean, default: false },   // a page is on its way
  epFailed: { type: Boolean, default: false },    // a page failed: stop, retry by hand
})
const emit = defineEmits(['close', 'back', 'genre', 'episode', 'showMore', 'loadPage'])
const { t } = useI18n()

const EP_PAGE = 60
// the grid pages itself (infinite scroll) wherever IntersectionObserver
// exists: no «cargar más» in the way, and the client-side cap is pointless —
// the server pages (60 at a time) are the pagination. Without the observer
// the button stands as the fallback.
const ioOk = typeof IntersectionObserver !== 'undefined'
const autoGrid = computed(() => props.epGrid && ioOk)
const shownEps = computed(() => (autoGrid.value ? props.episodes
  : props.epShown ? props.episodes.slice(0, props.epShown) : props.episodes))

// broken poster: the fallback is decided by the shell, and forgotten on item change
const posterBroken = ref(false)
watch(() => props.poster, () => { posterBroken.value = false })
const posterOk = computed(() => props.poster && !posterBroken.value)

// Infinite scroll: a sentinel at the foot of the grid asks the card for the
// next page as it comes into view (a bit early, so the tiles are there before
// the user hits the bottom). The parent owns the pacing — it stops the
// sentinel when the channel runs out, and a failed page retires the
// auto-loader: hammering a plugin that just answered an error is not pacing.
const sentinel = ref(null)
let io = null
watch(sentinel, (el) => {
  if (io) { io.disconnect(); io = null }
  if (!el) return
  io = new IntersectionObserver(
    (entries) => { if (entries.some((e) => e.isIntersecting)) emit('loadPage') },
    { rootMargin: '600px 0px' })
  io.observe(el)
}, { flush: 'post' })
onBeforeUnmount(() => { if (io) io.disconnect() })
</script>

<template>
  <component :is="page ? 'div' : 'v-dialog'"
             v-bind="page ? { class: 'movie-page' }
                           : { modelValue: open, maxWidth: 860, class: 'vass-dialog-fluid' }"
             @update:model-value="emit('close')">
    <v-card variant="flat" color="surface" :class="['detail-card', page && 'page-card']">
      <v-progress-linear v-if="loading" indeterminate color="primary" />

      <!-- ══ page mode: full-width hero (modeled on the series detail page) ══ -->
      <div v-if="page" class="hero">
        <div v-if="heroBg" class="hero-bg" :style="{ backgroundImage: `url(${heroBg})` }" />
        <div class="hero-fade" />
        <div class="back-btn" :title="t('common.back')" @click="emit('close')">
          <v-icon size="22">mdi-arrow-left</v-icon>
        </div>
        <div class="hero-body">
          <div class="hero-poster" :class="{ wide: posterWide, round: posterRound }">
            <img v-if="posterOk" :src="poster" loading="lazy" :alt="title"
                 @error="posterBroken = true" />
            <div v-else class="poster-fallback"><v-icon size="40">{{ posterIcon }}</v-icon></div>
          </div>
          <div class="hero-info">
            <slot name="crumbs" />
            <h1 class="hero-title">
              <ProviderBadge v-if="provider" text :provider="provider" />{{ title }}
              <v-chip v-for="c in titleChips" :key="c.label" size="x-small"
                      :color="c.color" variant="tonal" class="ml-2"
                      :prepend-icon="c.icon">
                {{ c.label }}
              </v-chip>
            </h1>
            <div class="hero-meta">{{ metaLine }}</div>
            <slot name="ratings" />
            <div v-if="hasActions" class="hero-actions"><slot name="actions" :page="true" /></div>
            <div v-if="genres.length" class="d-flex flex-wrap ga-1 mt-3">
              <v-chip v-for="g in genres" :key="g" size="small" variant="tonal"
                      :class="genreAction && 'genre-chip'" :title="g"
                      @click="genreAction && emit('genre', g)">
                {{ g }}
              </v-chip>
            </div>
            <p v-if="summary" class="hero-summary">{{ summary }}</p>
          </div>
        </div>
      </div>

      <!-- page-mode sections: cast, details, extras, episodes -->
      <template v-if="page">
        <template v-if="cast.length">
          <div class="section-head">{{ t('detail.cast') }}</div>
          <CastRow :cast="cast" :hint="title" />
        </template>
        <template v-if="hasMedia && $slots.media">
          <div class="section-head">{{ t('detail.mediaDetails') }}</div>
          <slot name="media" />
        </template>
        <div class="page-body">
          <slot name="extra" />
          <slot name="notes" />
          <slot name="body" />
          <div v-if="episodes.length" class="eps">
            <div class="text-subtitle-2 mb-1">
              {{ episodesLabel || t('detail.episodes') }}
              <span class="text-caption text-medium-emphasis">
                · {{ t('detail.episodesCount', { n: episodes.length }) }}
              </span>
            </div>
            <!-- channel cards ride the YouTube-style grid: big 16:9 thumb
                 with the duration in the corner, title below, upload date -->
            <div v-if="epGrid" class="ep-grid">
              <div v-for="ep in shownEps" :key="ep.key" class="ep-tile"
                   @click="emit('episode', ep)">
                <div class="ep-t169">
                  <v-img v-if="ep.poster" :src="ep.poster" cover class="ep-timg" />
                  <div v-else class="ep-timg ep-noimg">
                    <v-icon size="26" color="#666">mdi-play-box-outline</v-icon>
                  </div>
                  <span v-if="ep.duration_ms" class="ep-badge">
                    {{ fmtDuration(ep.duration_ms) }}</span>
                </div>
                <div class="ep-t-title" :title="ep.title">{{ ep.title }}</div>
                <div v-if="ep.date" class="ep-t-date text-caption
                     text-medium-emphasis">{{ ep.date }}</div>
              </div>
            </div>
            <template v-else>
              <div v-for="ep in shownEps" :key="ep.key" class="ep"
                   @click="emit('episode', ep)">
                <v-img v-if="ep.poster" :src="ep.poster" cover class="ep-thumb" />
                <div v-else class="ep-thumb ep-noimg">
                  <v-icon size="20" color="#666">mdi-play-box-outline</v-icon>
                </div>
                <div class="ep-body">
                  <div class="d-flex align-center" style="gap: 8px">
                    <div class="ep-title text-truncate" :title="ep.title">{{ ep.title }}</div>
                    <span v-if="ep.duration_ms"
                          class="text-caption text-medium-emphasis ep-dur">
                      {{ fmtDuration(ep.duration_ms) }}</span>
                  </div>
                  <div v-if="ep.synopsis"
                       class="ep-syn text-caption text-medium-emphasis">
                    {{ ep.synopsis }}</div>
                </div>
                <v-icon :size="18" class="ep-play" flex-none
                        :color="ep.busy ? 'primary' : 'medium-emphasis'"
                        :icon="ep.busy ? 'mdi-loading mdi-spin'
                                : ep.audio_only ? 'mdi-music-box-outline'
                                                : 'mdi-play-circle-outline'" />
              </div>
            </template>
            <!-- infinite scroll: the foot of the grid asks for the next page -->
            <div v-if="autoGrid && epMore && !epFailed" ref="sentinel"
                 class="ep-sentinel">
              <v-progress-linear v-if="epLoading" indeterminate color="primary" />
            </div>
            <div v-if="episodes.length > shownEps.length" class="text-center mt-2">
              <v-btn variant="text" color="primary" @click="emit('showMore')">
                {{ t('detail.showMoreEps',
                     { n: Math.min(EP_PAGE, episodes.length - shownEps.length),
                       left: episodes.length - shownEps.length }) }}
              </v-btn>
            </div>
            <div v-else-if="epMore && (!autoGrid || epFailed)" class="text-center mt-2">
              <v-btn variant="text" color="primary" :loading="epLoading"
                     @click="emit('loadPage')">
                {{ t('detail.loadMoreEps') }}
              </v-btn>
            </div>
          </div>
        </div>
        <slot name="after" />
      </template>

      <!-- ══ dialog mode: header + poster on the left ══ -->
      <template v-if="!page">
        <div class="detail-head">
          <v-btn v-if="canBack" icon variant="text" size="small"
                 :title="t('common.back')" @click="emit('back')">
            <v-icon>mdi-arrow-left</v-icon>
          </v-btn>
          <v-spacer />
          <v-btn icon variant="text" size="small"
                 :title="t('detail.close')" @click="emit('close')">
            <v-icon>mdi-close</v-icon>
          </v-btn>
        </div>
        <div class="detail-body">
          <div class="detail-poster" :class="{ wide: posterWide, round: posterRound }">
            <img v-if="posterOk" :src="poster" loading="lazy" :alt="title"
                 @error="posterBroken = true" />
            <div v-else class="poster-fallback"><v-icon size="40">{{ posterIcon }}</v-icon></div>
          </div>
          <div class="detail-info">
            <!-- source-specific top line (e.g. the guide card's channel band):
                 the hero has no dialog counterpart, so crumbs render here too -->
            <slot name="crumbs" />
            <div class="text-h5 detail-title">
              <ProviderBadge v-if="provider" text :provider="provider" />{{ title }}
              <v-chip v-for="c in titleChips" :key="c.label" size="x-small"
                      :color="c.color" variant="tonal" class="ml-2"
                      :prepend-icon="c.icon">
                {{ c.label }}
              </v-chip>
            </div>
            <div class="text-body-2 text-medium-emphasis detail-meta">
              {{ metaLine }}
            </div>
            <div v-if="genres.length" class="d-flex flex-wrap ga-1 mt-2">
              <v-chip v-for="g in genres" :key="g" size="small" variant="tonal"
                      :class="genreAction && 'genre-chip'" :title="g"
                      @click="genreAction && emit('genre', g)">
                {{ g }}
              </v-chip>
            </div>
            <p v-if="summary" class="text-body-2 detail-summary">{{ summary }}</p>
            <template v-if="cast.length">
              <div class="text-caption detail-cast-head">{{ t('detail.cast') }}</div>
              <CastRow :cast="cast" :hint="title" class="mt-1" />
            </template>
            <slot name="extra" />
            <div v-if="hasActions" class="play-bar mt-4"><slot name="actions" :page="false" /></div>
            <slot name="notes" />
            <template v-if="hasMedia"><slot name="media" /></template>
            <slot name="body" />
            <div v-if="episodes.length" class="eps">
              <div class="text-subtitle-2 mb-1">
                {{ episodesLabel || t('detail.episodes') }}
                <span class="text-caption text-medium-emphasis">
                  · {{ t('detail.episodesCount', { n: episodes.length }) }}
                </span>
              </div>
              <div v-if="epGrid" class="ep-grid">
                <div v-for="ep in shownEps" :key="ep.key" class="ep-tile"
                     @click="emit('episode', ep)">
                  <div class="ep-t169">
                    <v-img v-if="ep.poster" :src="ep.poster" cover class="ep-timg" />
                    <div v-else class="ep-timg ep-noimg">
                      <v-icon size="26" color="#666">mdi-play-box-outline</v-icon>
                    </div>
                    <span v-if="ep.duration_ms" class="ep-badge">
                      {{ fmtDuration(ep.duration_ms) }}</span>
                  </div>
                  <div class="ep-t-title" :title="ep.title">{{ ep.title }}</div>
                  <div v-if="ep.date" class="ep-t-date text-caption
                       text-medium-emphasis">{{ ep.date }}</div>
                </div>
              </div>
              <template v-else>
                <div v-for="ep in shownEps" :key="ep.key" class="ep"
                     @click="emit('episode', ep)">
                  <v-img v-if="ep.poster" :src="ep.poster" cover class="ep-thumb" />
                  <div v-else class="ep-thumb ep-noimg">
                    <v-icon size="20" color="#666">mdi-play-box-outline</v-icon>
                  </div>
                  <div class="ep-body">
                    <div class="d-flex align-center" style="gap: 8px">
                      <div class="ep-title text-truncate" :title="ep.title">{{ ep.title }}</div>
                      <span v-if="ep.duration_ms"
                            class="text-caption text-medium-emphasis ep-dur">
                        {{ fmtDuration(ep.duration_ms) }}</span>
                    </div>
                    <div v-if="ep.synopsis"
                         class="ep-syn text-caption text-medium-emphasis">
                      {{ ep.synopsis }}</div>
                  </div>
                  <v-icon :size="18" class="ep-play" flex-none
                          :color="ep.busy ? 'primary' : 'medium-emphasis'"
                          :icon="ep.busy ? 'mdi-loading mdi-spin'
                                  : ep.audio_only ? 'mdi-music-box-outline'
                                                  : 'mdi-play-circle-outline'" />
                </div>
              </template>
              <!-- infinite scroll: the foot of the grid asks for the next page -->
              <div v-if="autoGrid && epMore && !epFailed" ref="sentinel"
                   class="ep-sentinel">
                <v-progress-linear v-if="epLoading" indeterminate color="primary" />
              </div>
              <div v-if="episodes.length > shownEps.length" class="text-center mt-2">
                <v-btn variant="text" color="primary" @click="emit('showMore')">
                  {{ t('detail.showMoreEps',
                       { n: Math.min(EP_PAGE, episodes.length - shownEps.length),
                         left: episodes.length - shownEps.length }) }}
                </v-btn>
              </div>
              <div v-else-if="epMore && (!autoGrid || epFailed)" class="text-center mt-2">
                <v-btn variant="text" color="primary" :loading="epLoading"
                       @click="emit('loadPage')">
                  {{ t('detail.loadMoreEps') }}
                </v-btn>
              </div>
            </div>
          </div>
        </div>
      </template>
    </v-card>
  </component>
</template>

<style scoped>
.detail-card { border-radius: 12px !important; overflow: hidden; }
/* page mode (route /movie/…, /plugin-ficha/…): normal view inside the shell's
   content area — no overlays: sidebar and toolbar on display */
.movie-page { position: relative; }
.page-card { position: static; background: transparent !important; border-radius: 0 !important; overflow: visible; }
.page-body { padding: 0; }

/* hero: modeled on the series detail page (width, banner, poster, buttons) */
.hero { position: relative; border-radius: 12px; overflow: hidden;
  background: rgb(var(--v-theme-surface)); min-height: 280px; }
.hero-bg { position: absolute; inset: 0;
  background-size: cover; background-position: center 20%; }
.hero-fade { position: absolute; inset: 0;
  background: linear-gradient(180deg, rgba(24, 24, 24, 0.35) 0%,
    rgba(24, 24, 24, 0.82) 70%, #181818 100%); }
.hero-body { position: relative; display: flex; gap: 26px;
  align-items: flex-end; padding: 28px; }
.hero-poster { flex: none; width: 170px; aspect-ratio: 2 / 3;
  border-radius: 10px; overflow: hidden; background: rgb(var(--v-theme-background));
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55); }
.hero-poster.wide { width: 300px; aspect-ratio: 16 / 9; }
.hero-poster.round { width: 150px; aspect-ratio: 1 / 1; border-radius: 50%; }
.hero-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.hero-info { min-width: 0; padding-bottom: 4px; }
.hero-title { font-size: 2rem; font-weight: 700; line-height: 1.15; }
.hero-meta { margin-top: 6px; font-size: 13px; color: #c9c9c9; }
.hero-actions { display: flex; align-items: center; gap: 8px; margin-top: 16px; flex-wrap: wrap; }
.hero-summary { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9; max-width: 760px; }
.back-btn { position: absolute; top: 14px; left: 14px; z-index: 3;
  width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18); transition: background 0.15s; }
.back-btn:hover { background: rgba(0, 0, 0, 0.8); }

.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 2px; }

@media (max-width: 700px) {
  .hero-body { flex-direction: column; align-items: flex-start; gap: 16px; padding: 20px; }
  .hero-poster { width: 130px; }
  .hero-poster.wide { width: 232px; }
}

.detail-head { display: flex; align-items: center; padding: 8px 12px 0; }
.detail-body { display: flex; gap: 24px; padding: 8px 24px 24px; }
.detail-poster {
  flex: none;
  width: 180px;
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-background));
}
.detail-poster.wide { width: 300px; aspect-ratio: 16 / 9; }
.detail-poster.round { width: 140px; aspect-ratio: 1 / 1; border-radius: 50%; }
.detail-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.detail-info { min-width: 0; flex: 1; }
.detail-title { font-weight: 600; line-height: 1.2; }
.detail-meta { margin-top: 4px; display: flex; gap: 6px; flex-wrap: wrap; }
.detail-summary { margin-top: 12px; line-height: 1.5; color: #c9c9c9; }
.detail-cast-head { margin-top: 12px; color: #a9a9a9; text-transform: uppercase; letter-spacing: 0.4px; }
.play-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.genre-chip { cursor: pointer; }
.genre-chip:hover { background: rgba(3, 169, 244, 0.3); color: #fff; }

/* flat episode list (plugins and whoever uses it): small poster, title,
   duration and synopsis; 60-at-a-time pagination for catalogs of thousands */
.eps { margin-top: 16px; }
.ep { display: flex; gap: 12px; align-items: center; padding: 8px 4px;
      cursor: pointer; border-radius: 8px; }
.ep:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.ep-thumb { width: 96px; height: 54px; flex: none; border-radius: 6px;
            overflow: hidden; background: rgb(var(--v-theme-surface-variant));
            display: flex; align-items: center; justify-content: center; }
.ep-noimg { display: flex; align-items: center; justify-content: center; }
.ep-body { min-width: 0; flex: 1; }
.ep-title { font-size: 14px; }
.ep-dur { flex: none; }
.ep-syn { display: -webkit-box; -webkit-line-clamp: 2;
          -webkit-box-orient: vertical; overflow: hidden; }
.ep-play { flex: none; }

/* channel listing, YouTube-style: big 16:9 tiles, duration in the corner,
   title below (two lines max) and the upload date under it */
.ep-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
           gap: 20px 16px; margin-top: 10px; }
.ep-tile { cursor: pointer; min-width: 0; }
.ep-t169 { position: relative; aspect-ratio: 16 / 9; border-radius: 8px;
           overflow: hidden; background: rgb(var(--v-theme-surface-variant)); }
.ep-timg { width: 100%; height: 100%; }
.ep-badge { position: absolute; right: 6px; bottom: 6px; background: rgba(0, 0, 0, 0.82);
            color: #fff; font-size: 11.5px; line-height: 1; padding: 3px 5px;
            border-radius: 4px; font-variant-numeric: tabular-nums; }
.ep-tile:hover .ep-t-title { color: #03a9f4; }
.ep-t-title { margin-top: 8px; font-size: 14px; line-height: 1.3;
              display: -webkit-box; -webkit-line-clamp: 2;
              -webkit-box-orient: vertical; overflow: hidden; }
.ep-t-date { margin-top: 2px; }
/* foot of the grid: the invisible strip that triggers the next page */
.ep-sentinel { height: 1px; margin-top: 8px; }
</style>
