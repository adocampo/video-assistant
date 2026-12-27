<script setup>
// Full-screen card of a person (route /person/:tmdbId): the door every cast
// face opens. TMDB's photo, name, birth and biography in the user's
// language, and the filmography as a grid of big posters — ordered by the
// calendar (newest first, the endpoint's doing), each poster marked against
// the libraries: green in your library (with its source badge), purple
// half-downloaded, orange waiting for the next season, red canceled; what
// can't be computed wears nothing. Two chips next to the heading filter the
// grid in memory: «in your libraries» and the kind (series / movies). A
// title you have jumps to its local card; the rest open the TMDB one, with
// its Seerr button.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarTitle, toolbarIcon } from '../lib/toolbar'
import { filterFilmography, SOURCE, STATE } from '../lib/personview'
import { whereMine } from '../lib/where'
import SourceIcon from '../components/SourceIcon.vue'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()

const tmdbId = computed(() => Number(route.params.tmdbId))
const d = ref(null)
const loading = ref(true)
const failed = ref(false)

// the two chips, in the view's memory only (the owner: no persistence):
// marked titles only, and one kind alone. Both ride the pure filter.
const onlyLib = ref(false)
const kind = ref('all')
const shown = computed(() =>
  filterFilmography(d.value?.filmography, { inLibrary: onlyLib.value, kind: kind.value }))
// a new person is a new question: the chips answer the old one no more
watch(tmdbId, () => { onlyLib.value = false; kind.value = 'all' })
// the kind chips are mutually exclusive and each one untoggles itself
function setKind(k) { kind.value = kind.value === k ? 'all' : k }

// a TMDB date at the precision it has (birthdays are full dates or nothing,
// but TMDB has been seen leaving the day at 00)
function fmtDate(iso) {
  if (!iso) return ''
  const [y, m, dd] = String(iso).split('-').map(Number)
  if (!y) return ''
  if (!m) return String(y)
  const dt = new Date(y, m - 1, dd || 1)
  return dt.toLocaleDateString(locale.value,
    dd ? { day: 'numeric', month: 'long', year: 'numeric' }
       : { month: 'long', year: 'numeric' })
}
const born = computed(() => {
  const x = d.value
  if (!x?.birthday) return ''
  const date = fmtDate(x.birthday)
  return x.birthplace
    ? t('person.bornPlace', { date, place: x.birthplace })
    : t('person.born', { date })
})
const died = computed(() => (d.value?.deathday
  ? t('person.died', { date: fmtDate(d.value.deathday) }) : ''))

// what a poster's click opens: the local card when the libraries have it,
// the TMDB card (with its Seerr button) when they don't
function go(f) {
  if (f.in_library && f.library_id != null && f.rating_key)
    router.push(f.kind === 'movie'
      ? `/movie/${f.library_id}/${f.rating_key}`
      : `/series/${f.library_id}/${f.rating_key}`)
  else router.push(`/tmdb/${f.kind}/${f.tmdb_id}`)
}

// the cyan frame (owner, 27-dic): «no lo tienes descargado, pero está en un
// servicio tuyo». Asked after the grid is up — the grid never waits on it —
// and only for the titles the libraries don't already mark (green wins).
const streaming = ref({})       // "kind:id" → the services that carry it
async function markStreaming() {
  const items = (d.value?.filmography || [])
    .filter((f) => f.tmdb_id && !f.in_library)
    .map((f) => ({ kind: f.kind, tmdb_id: f.tmdb_id }))
  if (!items.length) return
  const w = await whereMine(items)
  if (!disposed) streaming.value = w
}
function frameStyle(f) {
  const st = STATE[f.state]
  if (st) return { boxShadow: `0 0 0 2px ${st.color}` }
  if (streaming.value[`${f.kind}:${f.tmdb_id}`])
    return { boxShadow: '0 0 0 2px #00bcd4' }
  return null
}
function streamTitle(f) {
  const svcs = streaming.value[`${f.kind}:${f.tmdb_id}`]
  if (!svcs) return ''
  return t('person.onStreaming',
           { services: svcs.map((s) => s.name).join(', ') })
}

// the toolbar says who we're looking at (same late-cleanup dance as the
// title detail: the old view unmounts after the new one has spoken)
let myTitle = ''
let myIcon = ''
let disposed = false
async function load() {
  loading.value = true
  failed.value = false
  d.value = null
  streaming.value = {}
  try {
    const det = await api.get(`/api/person/${tmdbId.value}`, { lang: locale.value })
    if (!det) throw new Error('empty detail')
    if (!disposed) d.value = det
  } catch {
    if (!disposed) failed.value = true
  } finally {
    if (!disposed) loading.value = false
  }
  if (disposed || !d.value) return
  myTitle = toolbarTitle.value = d.value.name || t('person.title')
  myIcon = toolbarIcon.value = 'mdi-account-circle-outline'
  markStreaming()   // the cyan frames arrive on their own, the grid doesn't wait
}
onMounted(load)
watch(tmdbId, load)
function goBack() {
  // the usual arrow: back when there's a way back; a link opened from
  // scratch has none and router.back() would strand the tab on about:blank
  if (window.history.state?.back) router.back()
  else router.push('/')
}
onUnmounted(() => {
  disposed = true
  if (toolbarTitle.value === myTitle) toolbarTitle.value = ''
  if (toolbarIcon.value === myIcon) toolbarIcon.value = ''
})
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <template v-if="d">
      <div class="hero">
        <div class="back-btn" :title="t('tmdbd.back')" @click="goBack()">
          <v-icon size="22">mdi-arrow-left</v-icon>
        </div>
        <div class="hero-body">
          <div class="hero-photo">
            <img v-if="d.profile" :src="d.profile" :alt="d.name" />
            <div v-else class="poster-fallback"><v-icon size="40">mdi-account</v-icon></div>
          </div>
          <div class="hero-info">
            <h1 class="hero-title">{{ d.name }}</h1>
            <div v-if="born || died" class="hero-meta">
              <span v-if="born">{{ born }}</span>
              <span v-if="died" class="hero-died"> · {{ died }}</span>
            </div>
            <p v-if="d.bio" class="hero-bio">{{ d.bio }}</p>
          </div>
        </div>
      </div>

      <template v-if="d.filmography?.length">
        <div class="section-head">
          <span>{{ t('person.filmography') }}</span>
          <!-- the two filters, on the heading's own line: marked titles,
               and one kind alone (each chip untoggles itself) -->
          <div class="film-filters">
            <button type="button" class="f-chip"
                    :class="{ on: onlyLib }"
                    @click="onlyLib = !onlyLib">
              {{ t('person.filterInLibrary') }}
            </button>
            <button type="button" class="f-chip"
                    :class="{ on: kind === 'tv' }"
                    @click="setKind('tv')">
              {{ t('person.filterSeries') }}
            </button>
            <button type="button" class="f-chip"
                    :class="{ on: kind === 'movie' }"
                    @click="setKind('movie')">
              {{ t('person.filterMovies') }}
            </button>
          </div>
        </div>

        <div v-if="shown.length" class="film-grid">
          <div v-for="f in shown" :key="f.kind + ':' + f.tmdb_id"
               class="grid-card" @click="go(f)">
            <div class="grid-poster" :style="frameStyle(f)"
                 :title="streamTitle(f) || (STATE[f.state] ? t('person.state.' + f.state) : '')">
              <img v-if="f.poster" :src="f.poster" loading="lazy" :alt="f.title" />
              <div v-else class="poster-fallback">
                <v-icon size="30">{{ f.kind === 'movie' ? 'mdi-filmstrip' : 'mdi-television-classic' }}</v-icon>
              </div>
              <div v-if="SOURCE[f.source]" class="grid-src">
                <SourceIcon :source="SOURCE[f.source]" :size="15" />
              </div>
              <div v-if="STATE[f.state]" class="grid-state"
                   :style="{ background: STATE[f.state].color }"
                   :title="t('person.state.' + f.state)">
                <v-icon size="13" color="white">{{ STATE[f.state].icon }}</v-icon>
              </div>
            </div>
            <div class="grid-title text-truncate" :title="f.title">{{ f.title }}</div>
            <div class="grid-year">{{ f.year || '' }}</div>
          </div>
        </div>
        <div v-else class="filter-empty text-medium-emphasis">
          {{ t('person.filterEmpty') }}
        </div>
      </template>
    </template>

    <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
      <template v-if="failed">
        {{ t('tmdbd.loadFailed') }}
        <div class="mt-3">
          <v-btn size="small" variant="tonal" color="primary" @click="load">
            {{ t('tmdbd.retry') }}
          </v-btn>
        </div>
      </template>
      <template v-else>{{ t('browse.empty') }}</template>
    </div>
  </div>
</template>

<style scoped>
.hero {
  position: relative;
  border-radius: 12px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  min-height: 220px;
}
.hero-body { position: relative; display: flex; gap: 26px; align-items: flex-end; padding: 28px; }
.hero-photo {
  flex: none; width: 160px; aspect-ratio: 2 / 3;
  border-radius: 10px; overflow: hidden; background: rgb(var(--v-theme-background));
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
}
.hero-photo img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center; color: #4d4d4d;
}
.hero-info { min-width: 0; padding-bottom: 4px; }
.hero-title { font-size: 2rem; font-weight: 700; line-height: 1.15; }
.hero-meta { margin-top: 6px; font-size: 13px; color: #c9c9c9; }
.hero-died { color: #9e9e9e; }
.hero-bio { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9; max-width: 760px; white-space: pre-line; }
.back-btn {
  position: absolute; top: 14px; left: 14px; z-index: 3;
  width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18);
  transition: background 0.15s;
}
.back-btn:hover { background: rgba(0, 0, 0, 0.8); }

.section-head {
  display: flex; align-items: center; gap: 10px;
  font-size: 1.1rem; font-weight: 600; margin: 28px 0 14px;
}
.film-filters { margin-left: auto; display: flex; gap: 6px; flex-wrap: wrap; }
/* the palette's chip idiom: a pill that lights up when it speaks */
.f-chip {
  border: 1px solid rgba(var(--v-theme-on-surface), 0.16);
  background: transparent;
  color: rgba(var(--v-theme-on-surface), 0.7);
  border-radius: 999px;
  padding: 3px 12px;
  font-size: 12.5px;
  cursor: pointer;
  transition: background-color 0.12s, border-color 0.12s;
}
.f-chip.on {
  background: rgba(3, 169, 244, 0.16);
  border-color: #03a9f4;
  color: #fff;
}

.film-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 20px 16px;
}
.grid-card { cursor: pointer; min-width: 0; }
.grid-poster {
  position: relative;
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  transition: transform .15s;
}
.grid-card:hover .grid-poster { transform: translateY(-2px); }
.grid-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.grid-src {
  position: absolute; top: 6px; left: 6px; z-index: 2;
  width: 24px; height: 24px; border-radius: 6px;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.65); overflow: hidden;
}
.grid-state {
  position: absolute; top: 6px; right: 6px; z-index: 2;
  width: 22px; height: 22px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.5);
}
.grid-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.grid-year { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
.filter-empty { padding: 26px 0; text-align: center; font-size: 13.5px; }

@media (max-width: 700px) {
  .hero-body { flex-direction: column; align-items: flex-start; gap: 16px; padding: 20px; }
  .hero-photo { width: 120px; }
  .section-head { flex-wrap: wrap; }
}
</style>
