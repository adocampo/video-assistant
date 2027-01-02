<script setup>
// The detail template, one for all sources (Plex, Dispatcharr, files,
// plugins): hero with fanart + poster + title + meta + actions, synopsis,
// cast, details, and ONE body shape per kind of content — a movie wears its
// flat extras, a series wears the season list (rows that expand into their
// episodes, the source's pagination behind them), a channel or program
// wears the 16:9 grid. Related titles («similares») close the page. The
// shell does NOT call the API nor know sources: it receives normalized data
// and places each block; what is source-specific enters through slots
// (slot content is compiled at the caller, so its scoped styles travel
// with it).
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ProviderBadge from './ProviderBadge.vue'
import CastRow from './CastRow.vue'
import TileGrid from './TileGrid.vue'
import SeasonList from './SeasonList.vue'
import RecGrid from './RecGrid.vue'
import HeroTrailer from './HeroTrailer.vue'
import HeroThemeSong from './HeroThemeSong.vue'
import { gsettings } from '../lib/settings'
import { heroAuto, heroPlan, userActivated } from '../lib/trailer'

const props = defineProps({
  page: Boolean,                    // full-screen (route) or dialog
  open: Boolean,
  loading: Boolean,
  canBack: Boolean,                 // back button in the dialog header
  heroBg: String,                   // fanart/backdrop already resolved ('' = none)
  // the trailer the hero plays in place (owner, 20-dic): {key, name} from
  // TMDB — page mode only; no trailer, no button (never a ghost). The static
  // backdrop returns the moment the trailer is closed.
  trailer: { type: Object, default: null },
  // the theme song the hero can play instead (owner, 20-dic, heroAuto 'theme'):
  // {url, title, artist} from the core's iTunes probe — page mode only.
  // themePending says the probe is still in flight: a theme-autoplay card
  // waits for the answer before falling back (no flicker)
  themeSong: { type: Object, default: null },
  themePending: { type: Boolean, default: false },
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
  // the series shape: one row per season, expanding into its episodes
  // (SeasonList owns the look; the caller owns the data and the fetching)
  seasons: { type: Array, default: () => [] },
  epsOf: { type: Object, default: () => ({}) },
  epsBusy: { type: String, default: '' },
  seasonsLabel: { type: String, default: '' },
  seasonsSub: { type: String, default: '' },
  // the season covers' fallback (owner, 20-dic): a season without its own
  // poster wears the series' art — the caller hands the chain already
  // resolved (series poster → backdrop); the icon is only for a card with
  // no art at all
  seasonsFallback: { type: String, default: '' },
  // the «similares» section: TMDB related, dressed once for every source
  recs: { type: Array, default: () => [] },
  recsTitle: { type: String, default: '' },
  recsSub: { type: String, default: '' },
  recsOwnedLabel: { type: String, default: '' },
})
const emit = defineEmits(['close', 'back', 'genre', 'episode', 'showMore',
                          'loadPage', 'channel', 'season-toggle',
                          'season-open', 'open-rec'])
const { t } = useI18n()

// A long description doesn't belong in the column beside the poster: past a
// couple of paragraphs it earns the full width the layout has (under the
// the summary always rides inside the hero (owner, 20-dic: «la descripción,
// siempre encima»): the old rule that exiled long ones below the cast made
// two fichas of the same kind wear two layouts, and the hero column has
// plenty of width for them anyway.

const EP_PAGE = 60
// the client cap applies to every card: a channel keeps epShown level with
// its accumulated pages (the grid's sentinel is its pagination), while a
// program that answered 859 episodes at once shows 60 and wears the
// «mostrar más» button — 859 tiles at once is how a tab freezes
const shownEps = computed(() => (props.epShown
  ? props.episodes.slice(0, props.epShown) : props.episodes))

// broken poster: the fallback is decided by the shell, and forgotten on item change
const posterBroken = ref(false)
// the poster frame follows the art's real shape (owner, 20-dic): a vertical
// program poster never rides the 16:9 frame («recortado/tumbado»), and a 16:9
// thumbnail never gets squeezed into a 2:3 one. The prop is the guess before
// the pixels arrive; the pixels win.
const posterShape = ref('')   // '' unknown | 'tall' | 'wide'
watch(() => props.poster, () => { posterBroken.value = false; posterShape.value = '' })
function onPosterLoad(e) {
  const img = e.target
  if (img?.naturalWidth > 0 && img?.naturalHeight > 0)
    posterShape.value = img.naturalWidth >= img.naturalHeight ? 'wide' : 'tall'
}
const frameWide = computed(() => !props.posterRound
  && (posterShape.value ? posterShape.value === 'wide' : props.posterWide))
const posterOk = computed(() => props.poster && !posterBroken.value)

// --- the hero's own start (owner, 21-dic: independent switches, Settings → Interface) --
// The play button on the hero starts the trailer INSIDE the hero (the shared
// HeroTrailer wears it: cover across the frame, overlay controls); the
// gradient stays over it so the title and the actions keep reading. The
// music-note button plays the theme song over the backdrop.
// The global switches (gsettings.heroAuto + the per-source sound + the
// fallback) decide what starts by itself when the card opens — the decision
// is heroPlan's (lib/trailer, tested): sound degrades to muted with an
// unmute invite when the browsers refuse audio (direct load/F5), and a
// missing preferred thing falls to the other source when the fallback is
// on. The manual buttons are untouched: they always start with sound.
// Closing what plays returns the hero to its DEFAULT state per the setting
// (owner, 21-dic: «me irá a la opción por defecto y no se perderá la
// opción»): if the setting autoplays something and it's there, it plays
// again; if not, the fanart with its buttons — never a naked hero. The
// tune's natural end is not a close: it had its say and leaves it quiet.
const trailerOn = ref(false)
const trailerMuted = ref(false)
const trailerInvite = ref(false)
const themeOn = ref(false)
const themeMuted = ref(false)
const themeInvite = ref(false)
// the remount keys: closing and letting the default replay in the same tick
// keeps the flag at true, so the player must be forced to start fresh (a new
// key remounts it: a new audio element, a new embed — no paused ghost)
const trailerSeq = ref(0)
const themeSeq = ref(0)
// the user closed the hero's voice by hand (owner, 2-ene: «si cierro un
// tráiler y la sintonía, se me tiene que poner el fanart… y el usuario
// elige qué poner»): after a manual close the autoplay stays quiet for this
// card — fanart and the trailer/tune buttons, no ambush replay
const heroClosed = ref(false)
function heroCfg() {
  return {
    heroAuto: gsettings.value.heroAuto,
    heroTrailerSound: !!gsettings.value.heroTrailerSound,
    heroThemeSound: !!gsettings.value.heroThemeSound,
    heroFallback: !!gsettings.value.heroFallback,
  }
}
function maybeAutoplay() {
  // the pieces arrive async (trailer, theme, the setting itself): the card
  // autoplays whatever the switches say, never over what's already playing.
  // In theme mode the card waits for the probe to settle before choosing
  // trailer-or-tune (no flicker). Since 28-dic this rides BOTH modes: the
  // dialog wears the trailer too (owner: «¿no se supone que usan todos el
  // mismo template?» — it does now, cast and all)
  if (trailerOn.value || themeOn.value) return
  if (heroClosed.value) return
  if (heroAuto(gsettings.value.heroAuto) === 'theme' && props.themePending) return
  const plan = heroPlan(heroCfg(), {
    hasTrailer: !!props.trailer?.key,
    // the tune rides the hero's backdrop: the dialog has no hero to wear it,
    // so in dialog mode the plan only ever speaks of the trailer
    hasTheme: props.page && !!props.themeSong?.url,
    activated: userActivated(),
  })
  if (plan.play === 'theme') {
    themeMuted.value = plan.muted
    themeInvite.value = !!plan.unmuteInvite
    themeSeq.value++
    themeOn.value = true
  } else if (plan.play === 'trailer') {
    trailerMuted.value = plan.muted
    trailerInvite.value = !!plan.unmuteInvite
    trailerSeq.value++
    trailerOn.value = true
  }
}
// a new card (the title is its identity here): back to the backdrop
watch(() => props.title, () => {
  trailerOn.value = false
  themeOn.value = false
  heroClosed.value = false
  maybeAutoplay()
}, { immediate: true })
// the pieces arriving (trailer, theme, the probe settling) or the switches
// changing while the card is open: never over what's already playing
watch(() => [props.trailer?.key, props.themeSong?.url, props.themePending,
             gsettings.value.heroAuto, gsettings.value.heroTrailerSound,
             gsettings.value.heroThemeSound, gsettings.value.heroFallback],
  () => maybeAutoplay())
function startTrailer() {
  themeOn.value = false          // the trailer wins the hero's speakers
  heroClosed.value = false       // a fresh press: the user is choosing again
  trailerMuted.value = false
  trailerInvite.value = false
  trailerSeq.value++
  trailerOn.value = true
}
function startTheme() {
  trailerOn.value = false        // the tune wins the hero's speakers
  heroClosed.value = false
  themeMuted.value = false       // a manual press always speaks
  themeInvite.value = false
  themeSeq.value++
  themeOn.value = true
}
function stopTrailer() {
  trailerOn.value = false
  heroClosed.value = true        // closed by hand: the fanart stays, the
}                                // buttons wait for the user (2-ene)
function stopTheme() {
  themeOn.value = false
  heroClosed.value = true
}
function themeEnded() {
  themeOn.value = false          // the tune had its say: quiet backdrop, no replay
}
// the web player speaking means the hero falls silent (owner, 2-ene:
// «cuando reproduces algo en la web, si hay trailer o música, se tiene
// que parar y mostrar el fanart»): no double audio, and the static
// backdrop returns on the hero's own (trailerOn/themeOn false → hero-bg)
function silenceHero() {
  trailerOn.value = false
  themeOn.value = false
}
onMounted(() => window.addEventListener('vass:webplay', silenceHero))
onUnmounted(() => window.removeEventListener('vass:webplay', silenceHero))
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
        <!-- the trailer wears the backdrop's place while it plays (page mode
             only); the gradient rides over it so the hero text keeps reading -->
        <HeroTrailer v-if="trailerOn" :key="'t' + trailerSeq" :trailer="trailer"
                     :muted="trailerMuted"
                     :invite="trailerInvite" @close="stopTrailer" />
        <div v-else-if="heroBg" class="hero-bg" :style="{ backgroundImage: `url(${heroBg})` }" />
        <div class="hero-fade" />
        <!-- the theme song (heroAuto 'theme') doesn't cover the hero: the
             static backdrop stays and the tune rides on it — overlay controls
             and a music-note chip are all it adds -->
        <HeroThemeSong v-if="themeOn && themeSong" :key="'h' + themeSeq" :song="themeSong"
                       :muted="themeMuted" :invite="themeInvite"
                       @close="stopTheme" @ended="themeEnded" />
        <div class="back-btn" :title="t('common.back')" @click="emit('close')">
          <v-icon size="22">mdi-arrow-left</v-icon>
        </div>
        <div class="hero-body">
          <div class="hero-poster" :class="{ wide: frameWide, round: posterRound }">
            <img v-if="posterOk" :src="poster" loading="lazy" :alt="title"
                 @load="onPosterLoad" @error="posterBroken = true" />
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
            <div v-if="hasActions || (trailer && !trailerOn) || (themeSong && !themeOn)"
                 class="hero-actions">
              <!-- the trailer's own play: a click and the hero becomes the
                   screen; no trailer announced, no button (no ghost). The
                   icon is a film reel (Plex-style, owner 21-dic), not a
                   bare play triangle: it says cinema, not «play this file» -->
              <button v-if="trailer && !trailerOn" class="trailer-play"
                      :title="t('detail.trailer')" @click="startTrailer">
                <v-icon size="22">mdi-movie-roll</v-icon>
              </button>
              <!-- the tune's own play (owner, 21-dic: the hero always keeps
                   an action — never a naked backdrop): a music note, same
                   circle as the reel -->
              <button v-if="themeSong && !themeOn" class="trailer-play theme-play"
                      :title="t('detail.themePlay')" @click="startTheme">
                <v-icon size="22">mdi-music-note</v-icon>
              </button>
              <slot name="actions" :page="true" />
            </div>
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
        <!-- the cast rides INSIDE the hero while the trailer plays (owner's
             proof, 20-dic): the video wears this space too, the fade keeps
             the faces readable; the section below steps aside -->
        <div v-if="trailerOn && cast.length" class="hero-cast">
          <div class="section-head">{{ t('detail.cast') }}</div>
          <CastRow :cast="cast" :hint="title" />
        </div>
      </div>

      <!-- page-mode sections: cast, details, extras, episodes -->
      <template v-if="page">
        <template v-if="cast.length && !trailerOn">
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
          <!-- a series wears the season list (rows that expand into their
               episodes); a channel or program keeps the flat 16:9 grid -->
          <template v-if="seasons.length">
            <div class="section-head">{{ seasonsLabel || t('detail.seasons') }}</div>
            <div v-if="seasonsSub" class="section-sub">{{ seasonsSub }}</div>
            <SeasonList :seasons="seasons" :eps-of="epsOf" :eps-busy="epsBusy"
                        :fallback="seasonsFallback"
                        @toggle="emit('season-toggle', $event)"
                        @open="emit('season-open', $event)"
                        @episode="(e, s) => emit('episode', e, s)">
              <template v-if="$slots['season-extra']" #season-extra="sc">
                <slot name="season-extra" v-bind="sc" />
              </template>
              <template v-if="$slots['episode-still']" #episode-still="sc">
                <slot name="episode-still" v-bind="sc" />
              </template>
              <template v-if="$slots['episode-extra']" #episode-extra="sc">
                <slot name="episode-extra" v-bind="sc" />
              </template>
              <template v-if="$slots['season-foot']" #season-foot="sc">
                <slot name="season-foot" v-bind="sc" />
              </template>
            </SeasonList>
          </template>
          <div v-else-if="episodes.length" class="eps">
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
        <!-- «similares»: the related-titles section every ficha wears,
             dressed once here so Plex and the plugins look the same -->
        <div v-if="recs.length" class="page-body rec-section">
          <div class="section-head">{{ recsTitle || t('tmdbd.related') }}</div>
          <div v-if="recsSub" class="section-sub">{{ recsSub }}</div>
          <RecGrid :items="recs" :owned-label="recsOwnedLabel"
                   @open="emit('open-rec', $event)" />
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
          <div class="detail-poster" :class="{ wide: frameWide, round: posterRound }">
            <img v-if="posterOk" :src="poster" loading="lazy" :alt="title"
                 @load="onPosterLoad" @error="posterBroken = true" />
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
            <p v-if="summary" class="text-body-2 detail-summary">{{ summary }}</p>
            <!-- the trailer in the dialog (owner, 28-dic): the same player
                 the hero wears, in its own 16:9 frame, riding right above
                 the cast. The dialog is the other face of the same template
                 — Pluto or Plex, the trailer with its actors here too -->
            <div v-if="trailerOn && trailer" class="dialog-trailer">
              <HeroTrailer :key="'dt' + trailerSeq" :trailer="trailer"
                           :muted="trailerMuted" :invite="trailerInvite"
                           @close="stopTrailer" />
            </div>
            <template v-if="cast.length">
              <div class="text-caption detail-cast-head">{{ t('detail.cast') }}</div>
              <CastRow :cast="cast" :hint="title" class="mt-1" />
            </template>
            <slot name="extra" />
            <div v-if="hasActions" class="play-bar mt-4">
              <button v-if="trailer && !trailerOn" class="trailer-play"
                      :title="t('detail.trailer')" @click="startTrailer">
                <v-icon size="22">mdi-movie-roll</v-icon>
              </button>
              <slot name="actions" :page="false" />
            </div>
            <slot name="notes" />
            <template v-if="hasMedia"><slot name="media" /></template>
            <slot name="body" />
            <!-- the same body shapes as the page: seasons for a series,
                 the flat grid for a channel or program -->
            <template v-if="seasons.length">
              <div class="section-head">{{ seasonsLabel || t('detail.seasons') }}</div>
              <div v-if="seasonsSub" class="section-sub">{{ seasonsSub }}</div>
              <SeasonList :seasons="seasons" :eps-of="epsOf" :eps-busy="epsBusy"
                          :fallback="seasonsFallback"
                          @toggle="emit('season-toggle', $event)"
                          @open="emit('season-open', $event)"
                          @episode="(e, s) => emit('episode', e, s)">
                <template v-if="$slots['season-extra']" #season-extra="sc">
                  <slot name="season-extra" v-bind="sc" />
                </template>
                <template v-if="$slots['episode-still']" #episode-still="sc">
                  <slot name="episode-still" v-bind="sc" />
                </template>
                <template v-if="$slots['episode-extra']" #episode-extra="sc">
                  <slot name="episode-extra" v-bind="sc" />
                </template>
                <template v-if="$slots['season-foot']" #season-foot="sc">
                  <slot name="season-foot" v-bind="sc" />
                </template>
              </SeasonList>
            </template>
            <div v-else-if="episodes.length" class="eps">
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
.hero-fade { position: absolute; inset: 0; pointer-events: none;
  background: linear-gradient(180deg, rgba(24, 24, 24, 0.35) 0%,
    rgba(24, 24, 24, 0.82) 70%, #181818 100%); }
/* the trailer in the hero's place lives in HeroTrailer (shared with the TMDB
   card): same frame, same gradient over it — the fade is pointer-events:none
   so the player's own controls stay clickable */
.trailer-play { flex: none; width: 46px; height: 46px; border-radius: 50%;
  display: inline-flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.45); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.35); transition: background 0.15s; }
.trailer-play:hover { background: rgba(3, 169, 244, 0.85); }
.hero-body { position: relative; display: flex; gap: 26px;
  align-items: flex-end; padding: 28px; }
/* the cast inside the hero while the trailer wears it: same left gutter as
   the hero body, sitting over the video under the fade */
.hero-cast { position: relative; padding: 0 28px 26px; }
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
/* mobile portrait (owner, 2-ene: «que no haya tanta línea de chips y
   badges… el número de votos… los iconos pueden ir más juntos»): the vote
   counts are reading material for the couch, not the phone — the score is
   what matters at a glance, and with the counts gone the chips stop
   stacking one per line; the action icons, meanwhile, stop drifting apart
   (v-btn icon carries its own 48px of air) */
@media (max-width: 700px) {
  :deep(.rating-sub) { display: none; }
  .hero-actions { gap: 2px; }
  .hero-actions :deep(.v-btn.icon) { margin-inline: -5px; }
}
.hero-summary { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9;
  max-width: 760px; white-space: pre-wrap; }
.back-btn { position: absolute; top: 14px; left: 14px; z-index: 3;
  width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18); transition: background 0.15s; }
.back-btn:hover { background: rgba(0, 0, 0, 0.8); }

.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 2px; }
.section-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); margin-bottom: 10px; }
.rec-section { padding-top: 8px; }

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
/* the trailer's frame in the dialog: its own 16:9 band, the same HeroTrailer
   as the hero (its absolute fill finds this box as its stage) */
.dialog-trailer { position: relative; margin-top: 16px; aspect-ratio: 16 / 9;
  border-radius: 10px; overflow: hidden; background: #000; }
.play-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.genre-chip { cursor: pointer; }
.genre-chip:hover { background: rgba(3, 169, 244, 0.3); color: #fff; }

/* episode listing: the 16:9 tile grid lives in TileGrid — the one shape
   every plugin list wears (the narrow list died 17-dic: thumbnails
   everywhere, and a click that opens the ficha, never a play) */
.eps { margin-top: 16px; }
</style>
