<script setup>
// The detail template, one for all sources (Plex, Dispatcharr, files,
// plugins): hero with fanart + poster + title + meta + actions, synopsis,
// cast, details and episode list with pagination. The shell does NOT call
// the API nor know sources: it receives normalized data and places each
// block; what is source-specific enters through slots (slot content is
// compiled at the caller, so its scoped styles travel with it).
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ProviderBadge from './ProviderBadge.vue'
import CastRow from './CastRow.vue'
import TileGrid from './TileGrid.vue'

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
  // the channel the item belongs to ({name}): painted right after the meta
  // line as a door to the channel's own card (emit 'channel'). Absent, the
  // meta line is plain text — a name that goes nowhere never dresses as link
  metaChannel: { type: Object, default: null },
  genres: { type: Array, default: () => [] },
  genreAction: { type: Boolean, default: true },   // clickable chips
  summary: String,
  cast: { type: Array, default: () => [] },       // [{name, role?, thumb?}]
  hasActions: Boolean,              // actions slot (play + tracks)
  hasMedia: Boolean,                // technical details slot
  episodes: { type: Array, default: () => [] },   // normalized rows
  epShown: { type: Number, default: 0 },          // pagination; 0 = all
  episodesLabel: { type: String, default: '' },   // «Vídeos» on channels
  epMore: { type: Boolean, default: false },      // the plugin has more pages
  epLoading: { type: Boolean, default: false },   // a page is on its way
  epFailed: { type: Boolean, default: false },    // a page failed: stop, retry by hand
})
const emit = defineEmits(['close', 'back', 'genre', 'episode', 'showMore', 'loadPage', 'channel'])
const { t } = useI18n()

// A long description doesn't belong in the column beside the poster: past a
// couple of paragraphs it earns the full width the layout has (under the
// hero on the page, under the poster row in the dialog) and breathes with
// its own line breaks. Short ones stay where they always were.
const WIDE_SUMMARY = 300
const wide = computed(() => (props.summary || '').length > WIDE_SUMMARY)

const EP_PAGE = 60
// the client cap applies to every card: a channel keeps epShown level with
// its accumulated pages (the grid's sentinel is its pagination), while a
// program that answered 859 episodes at once shows 60 and wears the
// «mostrar más» button — 859 tiles at once is how a tab freezes
const shownEps = computed(() => (props.epShown
  ? props.episodes.slice(0, props.epShown) : props.episodes))

// broken poster: the fallback is decided by the shell, and forgotten on item change
const posterBroken = ref(false)
watch(() => props.poster, () => { posterBroken.value = false })
const posterOk = computed(() => props.poster && !posterBroken.value)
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
            <div class="hero-meta">
              <span v-if="metaLine">{{ metaLine }}</span>
              <span v-if="metaLine && metaChannel"> · </span>
              <a v-if="metaChannel" class="meta-chan" :title="metaChannel.name"
                 @click="emit('channel')">{{ metaChannel.name }}</a>
            </div>
            <slot name="ratings" />
            <div v-if="hasActions" class="hero-actions"><slot name="actions" :page="true" /></div>
            <div v-if="genres.length" class="d-flex flex-wrap ga-1 mt-3">
              <v-chip v-for="g in genres" :key="g" size="small" variant="tonal"
                      :class="genreAction && 'genre-chip'" :title="g"
                      @click="genreAction && emit('genre', g)">
                {{ g }}
              </v-chip>
            </div>
            <p v-if="summary && !wide" class="hero-summary">{{ summary }}</p>
          </div>
        </div>
      </div>

      <!-- a long description takes the page's own width: the column beside
           the poster was never its size -->
      <p v-if="page && wide" class="page-summary">{{ summary }}</p>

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
            <!-- the episode list is the YouTube-style grid for every card:
                 big 16:9 thumb with the duration in the corner, title below,
                 the sub line under it (the narrow list died 17-dic) -->
            <TileGrid :items="shownEps" :more="epMore" :loading="epLoading"
                      :failed="epFailed" :cap-left="episodes.length - shownEps.length"
                      :cap-step="EP_PAGE"
                      @tile="emit('episode', $event)" @load-page="emit('loadPage')"
                      @show-more="emit('showMore')" />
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
              <span v-if="metaLine">{{ metaLine }}</span>
              <span v-if="metaLine && metaChannel"> · </span>
              <a v-if="metaChannel" class="meta-chan" :title="metaChannel.name"
                 @click="emit('channel')">{{ metaChannel.name }}</a>
            </div>
            <div v-if="genres.length" class="d-flex flex-wrap ga-1 mt-2">
              <v-chip v-for="g in genres" :key="g" size="small" variant="tonal"
                      :class="genreAction && 'genre-chip'" :title="g"
                      @click="genreAction && emit('genre', g)">
                {{ g }}
              </v-chip>
            </div>
            <p v-if="summary && !wide" class="text-body-2 detail-summary">{{ summary }}</p>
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
              <TileGrid :items="shownEps" :more="epMore" :loading="epLoading"
                        :failed="epFailed" :cap-left="episodes.length - shownEps.length"
                        :cap-step="EP_PAGE"
                        @tile="emit('episode', $event)" @load-page="emit('loadPage')"
                        @show-more="emit('showMore')" />
            </div>
          </div>
        </div>
        <!-- the long description, full card width: same rule as the page -->
        <p v-if="wide" class="page-summary dialog-summary">{{ summary }}</p>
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
/* the channel name in the meta line: a door, not decoration */
.meta-chan { color: #4fc3f7; cursor: pointer; text-decoration: none; }
.meta-chan:hover { text-decoration: underline; }
.hero-actions { display: flex; align-items: center; gap: 8px; margin-top: 16px; flex-wrap: wrap; }
.hero-summary { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9;
  max-width: 760px; white-space: pre-wrap; }
/* a description long enough to own the layout: full width, its own breaks */
.page-summary { white-space: pre-wrap; font-size: 13.5px; line-height: 1.55;
  color: #c9c9c9; margin: 18px 0 0; padding: 0 2px; }
.dialog-summary { padding: 0 24px 20px; margin-top: 4px; }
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
.detail-summary { margin-top: 12px; line-height: 1.5; color: #c9c9c9; white-space: pre-wrap; }
.detail-cast-head { margin-top: 12px; color: #a9a9a9; text-transform: uppercase; letter-spacing: 0.4px; }
.play-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.genre-chip { cursor: pointer; }
.genre-chip:hover { background: rgba(3, 169, 244, 0.3); color: #fff; }

/* episode listing: the 16:9 tile grid lives in TileGrid — the one shape
   every plugin list wears (the narrow list died 17-dic: thumbnails
   everywhere, and a click that opens the ficha, never a play) */
.eps { margin-top: 16px; }
</style>
