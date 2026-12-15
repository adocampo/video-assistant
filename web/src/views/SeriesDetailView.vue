<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import { toolbarCrumb, crumbs } from '../lib/toolbar'
import { useSeriesState } from '../lib/libstate'
import { plexKey, fileKey, watchOf, seenFor, resumeAt, progressPct,
         bulkWatch, markSeen, markUnseen } from '../lib/watch'
import { players, playerIcon, playOn } from '../lib/players'
import { gsettings } from '../lib/settings'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import ProviderBadge from '../components/ProviderBadge.vue'
import BrandIcon from '../components/BrandIcon.vue'
import CastRow from '../components/CastRow.vue'

// MA's artist detail, Series version: header with fanart, metadata and
// genres; seasons (like albums); related series (TMDB); and at the end,
// where each piece of data comes from (Provider details).

const props = defineProps({ libId: String, showKey: String })
const { t, locale } = useI18n()
const router = useRouter()
const route = useRoute()

// what this view set in the toolbar: I only clean what is still mine,
// and nothing gets written after unmount (fetches can arrive late)
let disposed = false
let myCrumb = ''
let myCrumbs = []

const libId = computed(() => Number(route.params.libId))
const showKey = computed(() => String(route.params.showKey))

const show = ref(null)
const seasons = ref([])
const libInfo = ref(null)
const tmdb = ref(null)
const recs = ref([])
const favorites = ref([])
const detail = ref(null)      // { libId, ratingKey } → ItemDetailDialog
const loading = ref(true)
const playBusy = ref(false)
const broken = ref(new Set())

const favKey = computed(() => `plex:${libId.value}:${showKey.value}`)
const favKeys = computed(() => new Set(favorites.value.map((f) => f.item_key)))
const isFav = computed(() => favKeys.value.has(favKey.value))

const tmdbId = computed(() => {
  const g = (show.value?.guids || []).find((x) => x.startsWith('tmdb://'))
  return g ? Number(g.slice(7)) : null
})

const heroBg = computed(() => {
  if (show.value?.art) return imgUrl(libId.value, show.value.art)
  if (tmdb.value?.backdrop) return tmdb.value.backdrop
  return ''
})
const poster = computed(() => {
  if (show.value?.thumb && !broken.value.has('poster'))
    return imgUrl(libId.value, show.value.thumb)
  return tmdb.value?.poster || ''
})

const metaLine = computed(() => {
  const s = show.value || {}
  const bits = []
  if (s.year) bits.push(s.year)
  if (seasons.value.length) bits.push(t('series.seasonsN', { n: seasons.value.length }))
  if (s.leafCount) bits.push(t('series.episodesN', { n: s.leafCount }))
  if (s.contentRating) bits.push(s.contentRating)
  if (s.rating) bits.push(`★ ${Number(s.rating).toFixed(1)}`)
  return bits.join(' · ')
})

const genres = computed(() =>
  show.value?.genre?.length ? show.value.genre : (tmdb.value?.genres || []))

// Plex seasons enriched with whatever TMDB knows (poster and synopsis) +
// the seasons TMDB knows about and you don't have yet: they come up marked,
// with their poster and (with Seerr) a button to request them
const seasonRows = computed(() => {
  const rows = seasons.value.map((s, i) => {
    const n = s.index ?? i + 1
    return { ...s, n, ts: tmdb.value?.seasons?.find((x) => x.season === n) }
  })
  const have = new Set(rows.map((r) => r.n))
  for (const x of tmdb.value?.seasons || []) {
    const n = x.season
    if (!n || n < 1 || have.has(n)) continue   // no specials nor duplicates
    rows.push({ missing: true, n, ts: x })
  }
  return rows.sort((a, b) => a.n - b.n)
})
const missingCount = computed(
  () => seasonRows.value.filter((s) => s.missing).length)
const seasonsSub = computed(() =>
  missingCount.value
    ? t('series.missingOf', { have: seasonRows.value.length - missingCount.value,
                              total: seasonRows.value.length })
    : t('series.inLibrary'))
// dead series according to TMDB: your detail should say so too — if it's
// canceled, the missing seasons are never going to arrive
const deadStatus = computed(() => {
  const s = tmdb.value?.status
  if (s === 'Canceled') return { key: 'canceled', color: 'error', icon: 'mdi-close-octagon' }
  if (s === 'Ended') return { key: 'ended', color: 'grey', icon: 'mdi-check-decagram' }
  return null
})

// --- Seerr: request the missing seasons ---
const seerr = ref({ configured: false })
const seerrBusy = ref(0)       // season number being requested
const seerrHref = computed(() => {
  const base = (gsettings.value.seerrUrl || '').replace(/\/+$/, '')
  if (!base || !seerr.value.configured || !tmdbId.value) return ''
  return `${base}/tv/${tmdbId.value}`
})
function seasonRequested(n) {
  const s = seerr.value
  if (!s.requested) return false
  return !!s.whole || !!(s.seasons || {})[n]
}
async function requestSeason(s) {
  seerrBusy.value = s.n
  try {
    await api.post('/api/seerr/request',
                   { kind: 'tv', tmdb_id: tmdbId.value, seasons: [s.n] })
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t('tmdbd.requestedNow') }))
    seerr.value = await api.get('/api/seerr/status',
      { kind: 'tv', tmdb_id: tmdbId.value }).catch(() => seerr.value)
  } catch (err) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t('tmdbd.requestFailed', { error: err.message || err }) }))
  } finally { seerrBusy.value = 0 }
}

// --- external ratings: same chips as on the TMDB detail ---
const ratings = ref({})
const ratingChips = computed(() => {
  const out = []
  const id = tmdb.value?.imdb_id
  if (tmdb.value?.rating)
    out.push({ brand: 'tmdb', label: 'TMDB',
               href: `https://www.themoviedb.org/tv/${tmdbId.value}`,
               score: Number(tmdb.value.rating).toFixed(1),
               sub: tmdb.value.vote_count
                 ? t('tmdbd.votesN', { n: tmdb.value.vote_count }) : '' })
  if (ratings.value.imdb)
    out.push({ brand: 'imdb', label: 'IMDb',
               href: id ? `https://www.imdb.com/title/${id}/` : '',
               score: ratings.value.imdb.score, sub: ratings.value.imdb.votes })
  if (ratings.value.rt)
    out.push({ brand: 'rt', label: 'Rotten Tomatoes',
               href: ratings.value.rt.url || '',
               score: ratings.value.rt.score,
               sub: ratings.value.rt.avg ? ratings.value.rt.avg + '/10' : '' })
  return out
})

// Tomatometer and Popcornmeter per season, in batches of three (same as on
// the external detail): each row fills in as it arrives
const rtS = ref({})
async function loadRtSeasons() {
  rtS.value = {}
  if (!tmdbId.value || !ratings.value.rt?.url) return
  const queue = seasonRows.value.map((s) => s.n).filter((n) => n > 0)
  async function worker() {
    while (queue.length) {
      const n = queue.shift()
      try {
        const r = await api.get(`/api/tmdb/ratings/tv/${tmdbId.value}/season/${n}`)
        if (r && (r.tomato || r.pop)) rtS.value = { ...rtS.value, [n]: r }
      } catch { /* no RT for that season */ }
    }
  }
  await Promise.all(Array.from({ length: 3 }, worker))
}

function goBack() {
  if (window.history.state?.back) router.back()
  else router.push('/series')
}

const providerRows = computed(() => {  const rows = []
  const l = libInfo.value
  if (l) {
    rows.push({
      icon: 'mdi-plex',
      title: `Plex Media Server Library (${l.server || l.title})`,
      badge: t('series.libraryBadge'),
      uri: `plex://${l.machine_id || '?'}/library/metadata/${showKey.value}`,
    })
  }
  rows.push({
    icon: 'mdi-database',
    title: t('series.vassLibrary'),
    uri: `library://series/${showKey.value}`,
  })
  if (tmdbId.value) {
    rows.push({
      icon: 'mdi-tmdb', title: 'TMDB',
      uri: `https://www.themoviedb.org/tv/${tmdbId.value}`, link: true,
    })
  }
  return rows
})

async function load() {
  loading.value = true
  tmdb.value = null
  recs.value = []
  // from one detail to another the expansion is not inherited: each series starts clean
  openSeasons.value = new Set()
  epsOf.value = {}
  tmdbSeasons.value = {}
  seerr.value = { configured: false }
  seerrBusy.value = 0
  try {
    const [item, kids, libs, favs] = await Promise.all([
      api.get(`/api/libraries/${libId.value}/item/${showKey.value}`, { lang: locale.value }),
      api.get(`/api/libraries/${libId.value}/children/${showKey.value}`, { lang: locale.value }),
      api.get('/api/libraries'),
      api.get('/api/favorites').catch(() => []),
    ])
    show.value = item
    seasons.value = kids
    favorites.value = favs
    libInfo.value = libs.find((x) => x.id === libId.value) || null
    if (disposed) return
    toolbarCrumb.value = item.title || ''
    myCrumb = toolbarCrumb.value
    myCrumbs = [{ title: t('nav.shows'), to: '/series' },
                { title: item.title || '' }]
    crumbs.value = myCrumbs
    const g = (item.guids || []).find((x) => x.startsWith('tmdb://'))
    if (g) {
      const id = Number(g.slice(7))
      const lang = locale.value
      tmdb.value = await api.get(`/api/tmdb/tv/${id}`, { lang }).catch(() => null)
      recs.value = (await api.get(`/api/tmdb/tv/${id}/recommendations`,
        { lang }).catch(() => [])) || []
      checkInLib()
      ratings.value = await api.get('/api/tmdb/ratings/tv/' + id, { lang })
        .catch(() => ({}))
      loadRtSeasons()   // the season badges arrive on their own
      // already requested on Seerr? (per-season report, without blocking the detail)
      api.get('/api/seerr/status', { kind: 'tv', tmdb_id: id })
        .then((r) => { if (r) seerr.value = r }).catch(() => {})
    }
  } catch {
    show.value = null
  } finally {
    loading.value = false
  }
}
onMounted(load)
// from "related" to another detail: the component gets reused
watch(() => [route.params.libId, route.params.showKey], load)
onUnmounted(() => {
  disposed = true
  if (toolbarCrumb.value === myCrumb) toolbarCrumb.value = ''
  if (crumbs.value === myCrumbs) crumbs.value = []
})

async function toggleFav() {
  const it = show.value
  if (!it) return
  try {
    if (isFav.value) {
      await api.delete(`/api/favorites?item_key=${encodeURIComponent(favKey.value)}`)
    } else {
      await api.post('/api/favorites', { item_key: favKey.value, kind: 'show',
        title: it.title, year: it.year, thumb: it.thumb })
    }
    favorites.value = await api.get('/api/favorites').catch(() => favorites.value)
  } catch { /* what to do */ }
}

// MA-style "Play", but wise: to the first unwatched episode (per VASS,
// with Plex as fallback); if you've seen it all, to the one you're halfway
// through; and if not, to the last one. The episode's detail does the rest
// (and it will ask whether to resume).
async function playFirst() {
  playBusy.value = true
  try {
    const eps = await api.get(`/api/libraries/${libId.value}/leaves/${showKey.value}`,
                              { lang: locale.value })
    const seen = (e) => seenFor(plexKey(libId.value, e.ratingKey), !!e.viewCount)
    const ep = eps.find((e) => !seen(e))
      || eps.find((e) => resumeAt(plexKey(libId.value, e.ratingKey)) > 0)
      || eps[eps.length - 1]
    if (!ep) return
    if (gsettings.value.movieDetail !== "popup")
      router.push(`/movie/${libId.value}/${ep.ratingKey}`)
    else detail.value = { libId: libId.value, ratingKey: ep.ratingKey }
  } catch { /* what to do */ } finally {
    playBusy.value = false
  }
}

// mark the whole series watched/unwatched: the server expands the key to
// all its episodes (allLeaves) and tells Plex in one go
const markBusy = ref(false)
async function markShow(watched) {
  markBusy.value = true
  try { await bulkWatch(libId.value, [showKey.value], watched) }
  finally { markBusy.value = false }
}

function openSeason(s) {
  router.push(`/series/${libId.value}/${showKey.value}/season/${s.ratingKey}`)
}

// --- expandable seasons: click on the row → the chapters come out right
// here (like MA's albums); click on the photo or the arrow → the season
// page. Episodes are fetched the first time each season opens and stay cached
const openSeasons = ref(new Set())
const epsOf = ref({})        // season ratingKey → episodes
const epBusy = ref('')
const tmdbSeasons = ref({})  // season number → TMDB data (stills, synopsis)
const quickBusy = ref('')    // episode being quick-played

// the missing seasons have no ratingKey: they expand with a pseudokey
// and their episodes come from TMDB (already cached in tmdbSeasons)
const sKey = (s) => (s.missing ? `tmdb-s${s.n}` : s.ratingKey)
const isExpanded = (s) => openSeasons.value.has(sKey(s))
async function toggleSeasonOpen(s) {
  const open = new Set(openSeasons.value)
  const key = sKey(s)
  if (open.has(key)) {
    open.delete(key)
    openSeasons.value = open
    return
  }
  open.add(key)
  openSeasons.value = open
  if (s.missing) {
    if (tmdbId.value && !tmdbSeasons.value[s.n]) {
      epBusy.value = key
      try {
        const r = await api.get(`/api/tmdb/tv/${tmdbId.value}/season/${s.n}`,
                                { lang: locale.value })
        if (r) tmdbSeasons.value = { ...tmdbSeasons.value, [s.n]: r }
      } catch { /* no TMDB episodes for that season */ }
      finally { epBusy.value = '' }
    }
    return
  }
  if (!epsOf.value[s.ratingKey]) {
    epBusy.value = s.ratingKey
    try {
      const eps = await api.get(`/api/libraries/${libId.value}/children/${s.ratingKey}`,
                                { lang: locale.value })
      epsOf.value = { ...epsOf.value, [s.ratingKey]: eps || [] }
    } catch { epsOf.value = { ...epsOf.value, [s.ratingKey]: [] } }
    finally { epBusy.value = '' }
  }
  // TMDB stills and synopsis for that season, without blocking the row
  if (tmdbId.value && !tmdbSeasons.value[s.n]) {
    api.get(`/api/tmdb/tv/${tmdbId.value}/season/${s.n}`, { lang: locale.value })
      .then((r) => { if (r) tmdbSeasons.value = { ...tmdbSeasons.value, [s.n]: r } })
      .catch(() => {})
  }
}

// episode watching: what VASS knows rules, Plex's counter as fallback
function epKey(e) {
  return e._fs ? fileKey(e._fs.src, e._fs.path) : plexKey(libId.value, e.ratingKey)
}
function epSeen(e) { return seenFor(epKey(e), e._fs ? false : !!e.viewCount) }
function epPct(e) {
  const w = watchOf(epKey(e))
  return w && !w.completed ? progressPct(epKey(e)) : 0
}
const tmdbEp = (e, n) =>
  tmdbSeasons.value[n]?.episodes?.find((x) => x.episode === e.index) || null
// thumbnail: TMDB still → Plex thumb → icon (each failing source is marked)
function epStill(e, n) {
  const te = tmdbEp(e, n)
  if (te?.still && !broken.value.has(`t${e.ratingKey}`)) return { url: te.still, tag: 't' }
  if (e.thumb && !broken.value.has(`p${e.ratingKey}`)) return { url: imgUrl(libId.value, e.thumb), tag: 'p' }
  return null
}
function epAir(e, n) {
  return tmdbEp(e, n)?.air_date || e.originallyAvailableAt || ''
}
function epSummary(e, n) {
  return tmdbEp(e, n)?.overview || e.summary || ''
}

// click on the episode row: the chapter's detail (page or popup, depending
// on the setting), which is the one with audio/subs tracks and all the fine stuff
function openEp(e) {
  if (gsettings.value.movieDetail !== "popup")
    router.push(`/movie/${libId.value}/${e.ratingKey}`)
  else detail.value = { libId: libId.value, ratingKey: e.ratingKey }
}

// hover play: you pick the screen and it starts straight away, with VASS's
// saved point if there is one; audio and subs come from the server (tuning
// that goes in the detail)
async function quickPlay(s, e, p) {
  quickBusy.value = e.ratingKey
  try {
    const start = resumeAt(epKey(e), (e.viewOffset || 0) / 1000)
    const target = e._darr
      ? { kind: 'darrvod', src_id: e._darr.src, ctype: e._darr.ctype,
          uuid: e._darr.uuid, title: e.title, lib_id: libId.value,
          rating_key: e.ratingKey, dur: Math.round((e.duration || 0) / 1000) }
      : e._fs
        ? { kind: 'file', src_id: e._fs.src, path: e._fs.path }
        : { kind: 'plex', lib_id: libId.value, rating_key: e.ratingKey }
    const r = await playOn(p.id, target, '', '', {
      title: e.title,
      subtitle: `${show.value?.title || ''} · ${t('detail.season')} ${s.n} · E${e.index}`,
      thumb: e.thumb ? imgUrl(libId.value, e.thumb) : poster.value,
      art: show.value?.art ? imgUrl(libId.value, show.value.art) : '',
      watchKind: 'episode',
    }, start)
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: t('play.started', { title: r.title || e.title, player: r.player || p.name }),
    }))
  } catch (err) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: err.message || String(err) }))
  } finally { quickBusy.value = '' }
}

// single watched/unwatched of the episode; if the season or the series were
// marked whole by VASS, unmarking a chapter drops those marks
async function toggleEp(s, e) {
  const key = epKey(e)
  if (epSeen(e)) {
    await markUnseen(key)
    for (const mk of [s.ratingKey, showKey.value].map((k) => plexKey(libId.value, k)))
      if (watchOf(mk)?.completed) await markUnseen(mk)
  } else {
    await markSeen({ itemKey: key, kind: 'episode', title: e.title || '',
                     duration: Math.round((e.duration || 0) / 1000) })
  }
}

// watched/unwatched per season from the series detail. Preference order:
// the season's VASS row > the whole-series VASS row (marking the series
// paints all its seasons) > Plex's report of the season
const seasonBusyKey = ref('')
function seasonSeen(s) {
  const plexDone = s.leafCount > 0 && (s.viewedLeafCount || 0) >= s.leafCount
  return seenFor(plexKey(libId.value, s.ratingKey),
                 seenFor(plexKey(libId.value, showKey.value), plexDone))
}
async function toggleSeason(s) {
  seasonBusyKey.value = s.ratingKey
  try {
    const was = seasonSeen(s)
    await bulkWatch(libId.value, [s.ratingKey], !was)
    // if the whole series was marked by VASS, it isn't anymore
    if (was) {
      const sk = plexKey(libId.value, showKey.value)
      if (watchOf(sk)?.completed) await markUnseen(sk)
    }
  } finally { seasonBusyKey.value = '' }
}

// the detail's genres lead to the list filtered by that genre
function goGenre(g) {
  router.push({ path: '/series', query: { genre: g } })
}

// lowercase, without accents or punctuation: "Star Wars:" ↔ "star wars"
const norm = (s) => (s || '').toLowerCase().normalize('NFD')
  .replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9 ]+/g, ' ')
  .replace(/\s+/g, ' ').trim()

// "in your library" badge of the related titles: we ask about all the
// tmdb_ids in one go (the server answers from its index, without searching
// Plex by title: exact match by guid, not the fuzzy blunder of before)
const inLib = ref({})
const libState = useSeriesState()
// do you have it… but only halfway? (band "Partially downloaded")
const halfOwned = (id) => libState.states[id]?.complete === false
// frame color: blue up to date, purple missing some, green ended and
// complete, orange canceled and complete, red canceled and halfway (see libstate.js)
function frameClass(id) {
  const st = libState.states[id]
  if (!st) return {}
  if (st.state === 'canceled') return { canceled: st.complete, 'dead-partial': !st.complete }
  if (st.state === 'airing') return { ongoing: st.complete, partial: !st.complete }
  return { partial: !st.complete }   // ended: complete is the usual green
}
async function checkInLib() {
  if (!recs.value.length) return
  try {
    inLib.value = await api.get('/api/inlibrary',
      { tv: recs.value.map((r) => r.tmdb_id).join(',') })
    libState.check(recs.value.map((r) =>
      [r.tmdb_id, inLib.value[`tv:${r.tmdb_id}`]?.seasons]))
  } catch { inLib.value = {} }
}

// related title you already have → your detail; the one you don't → TMDB
// detail (synopsis, seasons, ratings and the request button via Seerr if you have it)
function openRelated(r) {
  const hit = inLib.value[`tv:${r.tmdb_id}`]
  // in a section not registered (library_id null) there's no own detail:
  // the TMDB detail says so and offers to add that library
  if (hit && hit.library_id) router.push(`/series/${hit.library_id}/${hit.ratingKey}`)
  else router.push(`/tmdb/tv/${r.tmdb_id}`)
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <template v-if="show">
      <!-- header with fanart -->
      <div class="hero">
        <div v-if="heroBg" class="hero-bg" :style="{ backgroundImage: `url(${heroBg})` }" />
        <div class="hero-fade" />
        <div class="back-btn" :title="t('tmdbd.back')" @click="goBack">
          <v-icon size="22">mdi-arrow-left</v-icon>
        </div>
        <div class="hero-body">
          <div class="hero-poster">
            <img v-if="poster" :src="poster" :alt="show.title"
                 @error="broken.add('poster')" />
            <div v-else class="poster-fallback">
              <v-icon size="40">mdi-television-classic</v-icon>
            </div>
          </div>
          <div class="hero-info">
            <h1 class="hero-title">
              <ProviderBadge text :provider="libInfo?.source_kind || 'other'" />{{ show.title }}
              <v-chip v-if="deadStatus" size="small" variant="tonal"
                      :color="deadStatus.color" class="status-chip">
                <v-icon start size="14">{{ deadStatus.icon }}</v-icon>
                {{ t(`tmdbd.status.${deadStatus.key}`) }}
              </v-chip>
            </h1>
            <div class="hero-meta">{{ metaLine }}</div>
            <div v-if="ratingChips.length || seerrHref" class="hero-ratings">
              <a v-for="r in ratingChips" :key="r.label" class="rating-chip"
                 :href="r.href || undefined" target="_blank" rel="noopener"
                 :title="r.label">
                <BrandIcon :brand="r.brand" :size="15" />
                <b>{{ r.score }}</b>
                <span v-if="r.sub" class="rating-sub">{{ r.sub }}</span>
              </a>
              <a v-if="seerrHref" class="rating-chip" :href="seerrHref"
                 target="_blank" rel="noopener" :title="t('tmdbd.openInSeerr')">
                <BrandIcon brand="seerr" :size="17" />
              </a>
            </div>
            <div class="hero-actions">
              <v-btn color="primary" variant="flat" prepend-icon="mdi-play"
                     :loading="playBusy" @click="playFirst">
                {{ t('series.play') }}
              </v-btn>
              <v-btn icon variant="text"
                     :color="isFav ? 'error' : undefined"
                     :title="t('series.favoritesOnly')" @click="toggleFav">
                <v-icon>{{ isFav ? 'mdi-heart' : 'mdi-heart-outline' }}</v-icon>
              </v-btn>
              <v-btn icon variant="text" :loading="markBusy"
                     :title="t('play.markSeen')" @click="markShow(true)">
                <v-icon>mdi-check-circle-outline</v-icon>
              </v-btn>
              <v-btn icon variant="text" :loading="markBusy"
                     :title="t('play.markUnseen')" @click="markShow(false)">
                <v-icon>mdi-eye-off-outline</v-icon>
              </v-btn>
            </div>
            <div v-if="genres.length" class="d-flex flex-wrap ga-1 mt-3">
              <v-chip v-for="g in genres" :key="g" size="small" variant="tonal"
                      class="genre-chip" :title="g" @click="goGenre(g)">
                {{ g }}
              </v-chip>
            </div>
            <p v-if="show.summary || tmdb?.overview" class="hero-summary">
              {{ show.summary || tmdb.overview }}
            </p>
            <!-- canceled + halfway: the missing seasons are never going to
                 air; better to say so here than to expect too much -->
            <v-alert v-if="deadStatus?.key === 'canceled' && missingCount"
                     type="error" variant="tonal" density="compact"
                     icon="mdi-close-octagon" class="mt-3">
              {{ t('series.canceledNever') }}
            </v-alert>
          </div>
        </div>
      </div>

      <!-- cast: TMDB brings the series' cast (the own-series details now
           look just like the TMDB ones) -->
      <template v-if="tmdb?.cast?.length">
        <div class="section-head">{{ t('tmdbd.cast') }}</div>
        <CastRow :cast="tmdb.cast" :hint="tmdb.title" />
      </template>

      <!-- seasons (the series' "albums"): clicking the row expands them right
           here; the photo or the arrow goes to the season's page -->
      <div class="section-head">{{ t('series.seasons') }}</div>
      <div class="section-sub">{{ seasonsSub }}</div>
      <template v-for="s in seasonRows" :key="sKey(s)">
        <!-- seasons you don't have yet: TMDB poster with a red border and
             badge; they expand with their episodes (TMDB preview) and, with
             Seerr configured, they get requested right from here -->
        <template v-if="s.missing">
          <div class="season-row missing" :class="{ open: isExpanded(s) }"
               @click="toggleSeasonOpen(s)">
            <div class="season-cover missing-cover">
              <img v-if="s.ts?.poster" :src="s.ts.poster" loading="lazy" :alt="s.ts?.title || ''" />
              <div v-else class="poster-fallback"><v-icon size="22">mdi-television-classic</v-icon></div>
            </div>
            <div class="season-main">
              <div class="season-title">
                {{ s.ts?.title || t('series.seasonN', { n: s.n }) }}
                <span class="missing-badge">
                  <v-icon size="12">mdi-book-alert-outline</v-icon>
                  {{ t('series.missingBadge') }}
                </span>
              </div>
              <div class="season-sub">
                {{ [t('series.seasonN', { n: s.n }),
                    (s.ts?.air_date || '').slice(0, 4),
                    s.ts?.episode_count ? t('series.episodesN', { n: s.ts.episode_count }) : '',
                ].filter(Boolean).join(' · ') }}
                <span v-if="rtS[s.n]?.tomato" class="rt-badge"
                      :title="`Tomatometer${rtS[s.n].avg ? ' · ' + rtS[s.n].avg + '/10' : ''}`">
                  <BrandIcon brand="rt" :size="12" /> {{ rtS[s.n].tomato }}%
                </span>
                <span v-if="rtS[s.n]?.pop" class="rt-badge" title="Popcornmeter">
                  <v-icon size="13" color="#f5c518">mdi-popcorn</v-icon>
                  {{ rtS[s.n].pop }}%
                </span>
              </div>
              <div v-if="s.ts?.overview" class="season-overview">{{ s.ts.overview }}</div>
            </div>
            <v-chip v-if="seasonRequested(s.n)" size="small" variant="tonal" color="success"
                    :title="t('tmdbd.alreadyRequested')">
              <v-icon size="13" class="me-1">mdi-check-circle</v-icon>{{ t('tmdbd.requestedNow') }}
            </v-chip>
            <v-btn v-else-if="seerr.configured" size="small" variant="tonal" color="primary"
                   :loading="seerrBusy === s.n" :title="t('series.requestSeason')"
                   @click.stop="requestSeason(s)">
              <v-icon size="15" class="me-1">mdi-bell-plus-outline</v-icon>{{ t('tmdbd.request') }}
            </v-btn>
            <v-icon size="16" class="season-go" :title="t('series.viewSeason')">
              {{ isExpanded(s) ? 'mdi-chevron-up' : 'mdi-chevron-down' }}
            </v-icon>
          </div>
          <div v-if="isExpanded(s)" class="season-eps">
            <v-progress-linear v-if="epBusy === sKey(s)" indeterminate color="primary" />
            <div v-for="e in tmdbSeasons[s.n]?.episodes || []" :key="e.episode"
                 class="ep-row">
              <div class="ep-still">
                <img v-if="e.still" :src="e.still" loading="lazy" :alt="e.title" />
                <div v-else class="poster-fallback"><v-icon size="20">mdi-image-outline</v-icon></div>
              </div>
              <div class="ep-main">
                <div class="ep-title">
                  <span class="ep-num">{{ e.episode }}</span>
                  <span class="text-truncate">{{ e.title }}</span>
                </div>
                <div class="ep-meta">
                  {{ [e.air_date, e.runtime ? t('tmdbd.runtimeMin', { n: e.runtime }) : '']
                       .filter(Boolean).join(' · ') }}
                </div>
                <div v-if="e.overview" class="ep-summary">{{ e.overview }}</div>
              </div>
            </div>
          </div>
        </template>
        <div v-else class="season-row" :class="{ open: isExpanded(s) }"
             @click="toggleSeasonOpen(s)">
          <div class="season-cover" :title="t('series.viewSeason')"
               @click.stop="openSeason(s)">
            <img v-if="s.thumb" :src="imgUrl(libId, s.thumb)" loading="lazy" :alt="s.title" />
            <img v-else-if="s.ts?.poster" :src="s.ts.poster" loading="lazy" :alt="s.title" />
            <div v-else class="poster-fallback"><v-icon size="22">mdi-television-classic</v-icon></div>
          </div>
          <div class="season-main">
            <div class="season-title">{{ s.title }}</div>
            <div class="season-sub">
              {{ [t('series.seasonN', { n: s.n }),
                  s.year || (s.ts?.air_date || '').slice(0, 4),
                  s.leafCount ? t('series.episodesN', { n: s.leafCount })
                    : (s.ts?.episode_count ? t('series.episodesN', { n: s.ts.episode_count }) : ''),
              ].filter(Boolean).join(' · ') }}
              <span v-if="rtS[s.n]?.tomato" class="rt-badge"
                    :title="`Tomatometer${rtS[s.n].avg ? ' · ' + rtS[s.n].avg + '/10' : ''}`">
                <BrandIcon brand="rt" :size="12" /> {{ rtS[s.n].tomato }}%
              </span>
              <span v-if="rtS[s.n]?.pop" class="rt-badge" title="Popcornmeter">
                <v-icon size="13" color="#f5c518">mdi-popcorn</v-icon>
                {{ rtS[s.n].pop }}%
              </span>
            </div>
          </div>
          <v-btn icon size="small" variant="text"
                 :title="t(seasonSeen(s) ? 'play.markUnseen' : 'play.markSeen')"
                 :loading="seasonBusyKey === s.ratingKey" @click.stop="toggleSeason(s)">
            <v-icon :color="seasonSeen(s) ? 'success' : 'grey'" size="18">
              {{ seasonSeen(s) ? 'mdi-eye' : 'mdi-eye-off-outline' }}
            </v-icon>
          </v-btn>
          <v-icon size="16" class="season-go" :title="t('series.viewSeason')"
                  @click.stop="openSeason(s)">mdi-chevron-right</v-icon>
        </div>

        <!-- the season's episodes, right here (only your own) -->
        <div v-if="!s.missing && isExpanded(s)" class="season-eps">
          <v-progress-linear v-if="epBusy === s.ratingKey" indeterminate color="primary" />
          <div v-for="e in epsOf[s.ratingKey] || []" :key="e.ratingKey"
               class="ep-row" @click="openEp(e)">
            <div class="ep-still">
              <img v-if="epStill(e, s.n)" :src="epStill(e, s.n).url" loading="lazy"
                   :alt="e.title"
                   @error="broken.add(`${epStill(e, s.n).tag}${e.ratingKey}`)" />
              <div v-else class="poster-fallback"><v-icon size="20">mdi-play-box-outline</v-icon></div>
              <span v-if="!epSeen(e)" class="ep-unseen" :title="t('series.unwatched')" />
              <div v-if="epPct(e)" class="watch-progress">
                <div :style="{ width: epPct(e) + '%' }" />
              </div>
              <v-icon v-if="epSeen(e)" size="16" class="ep-seen"
                      color="success" fill="currentColor">mdi-check-circle</v-icon>
              <!-- hover: play straight to the screen you choose -->
              <v-menu v-if="players.length" :offset="4" location="top start">
                <template #activator="{ props: pp }">
                  <button v-bind="pp" class="ep-play" :title="t('play.playOn')"
                          @click.stop>
                    <v-icon v-if="quickBusy === e.ratingKey" :size="22"
                            icon="mdi-loading" spin />
                    <v-icon v-else :size="22">mdi-play</v-icon>
                  </button>
                </template>
                <v-list density="compact" min-width="200" class="py-1">
                  <v-list-item v-for="p in players" :key="p.id"
                               :prepend-icon="playerIcon(p)"
                               :disabled="quickBusy === e.ratingKey"
                               @click.stop="quickPlay(s, e, p)">
                    <v-list-item-title>{{ p.name }}</v-list-item-title>
                    <v-list-item-subtitle>{{ p.profile }}</v-list-item-subtitle>
                  </v-list-item>
                </v-list>
              </v-menu>
            </div>
            <div class="ep-main">
              <div class="ep-title">
                <span class="ep-num">{{ e.index }}</span>
                <span class="text-truncate">{{ e.title }}</span>
              </div>
              <div class="ep-meta">
                {{ [epAir(e, s.n), fmtDuration(e.duration)].filter(Boolean).join(' · ') }}
              </div>
              <div v-if="epSummary(e, s.n)" class="ep-summary">
                {{ epSummary(e, s.n) }}
              </div>
            </div>
            <v-btn icon size="x-small" variant="text" class="ep-mark"
                   :title="t(epSeen(e) ? 'play.markUnseen' : 'play.markSeen')"
                   @click.stop="toggleEp(s, e)">
              <v-icon size="17" :color="epSeen(e) ? 'success' : 'grey'">
                {{ epSeen(e) ? 'mdi-eye' : 'mdi-eye-off-outline' }}
              </v-icon>
            </v-btn>
          </div>
          <div v-if="!epBusy && !(epsOf[s.ratingKey] || []).length"
               class="text-caption text-medium-emphasis pa-2">
            {{ t('browse.empty') }}
          </div>
          <div class="eps-foot">
            <span class="eps-link" @click="openSeason(s)">
              <v-icon size="14" class="mr-1">mdi-open-in-page</v-icon>
              {{ t('series.viewSeason') }}
            </span>
          </div>
        </div>
      </template>

      <!-- related series -->
      <template v-if="recs.length">
        <div class="section-head">{{ t('series.related') }}</div>
        <div class="section-sub">{{ t('series.relatedFrom') }}</div>
        <div class="rec-grid">
          <div v-for="r in recs" :key="r.tmdb_id" class="rec-card" @click="openRelated(r)">
            <div class="rec-img" :class="{ owned: inLib[`tv:${r.tmdb_id}`],
                  ...frameClass(r.tmdb_id) }">
              <img :src="r.poster" loading="lazy" :alt="r.title" />
              <!-- a glance: what you already have is visible without entering -->
              <div v-if="inLib[`tv:${r.tmdb_id}`]" class="rec-owned">
                <v-icon size="13">{{ halfOwned(r.tmdb_id) ? 'mdi-download' : 'mdi-check-circle' }}</v-icon>
                {{ t(halfOwned(r.tmdb_id) ? 'series.partiallyDownloaded' : 'series.inLibrary') }}
              </div>
            </div>
            <div class="rec-title text-truncate">{{ r.title }}</div>
            <div class="rec-year">{{ r.year || '' }}</div>
          </div>
        </div>
      </template>

      <!-- where each piece of data comes from -->
      <div class="section-head">{{ t('series.providerDetails') }}</div>
      <div class="provider-list">
        <div v-for="(p, i) in providerRows" :key="i" class="provider-row">
          <v-icon size="22" class="provider-icon">{{ p.icon }}</v-icon>
          <div class="provider-main">
            <div class="provider-title">
              {{ p.title }}
              <v-chip v-if="p.badge" size="x-small" variant="outlined" class="ms-2">
                {{ p.badge }}
              </v-chip>
            </div>
            <a v-if="p.link" :href="p.uri" target="_blank" rel="noopener"
               class="provider-uri">{{ p.uri }}</a>
            <div v-else class="provider-uri">{{ p.uri }}</div>
          </div>
        </div>
      </div>
    </template>

    <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.empty') }}
    </div>

    <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
  </div>
</template>

<style scoped>
.hero {
  position: relative;
  border-radius: 12px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  min-height: 280px;
}
.hero-bg {
  position: absolute; inset: 0;
  background-size: cover; background-position: center 20%;
}
.hero-fade {
  position: absolute; inset: 0;
  background: linear-gradient(180deg, rgba(24, 24, 24, 0.35) 0%,
    rgba(24, 24, 24, 0.82) 70%, #181818 100%);
}
.hero-body {
  position: relative;
  display: flex; gap: 26px; align-items: flex-end;
  padding: 28px;
}
.hero-poster {
  flex: none; width: 170px; aspect-ratio: 2 / 3;
  border-radius: 10px; overflow: hidden; background: rgb(var(--v-theme-background));
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
}
.hero-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.hero-info { min-width: 0; padding-bottom: 4px; }
.hero-title { font-size: 2rem; font-weight: 700; line-height: 1.15; }
.hero-title .status-chip { margin-left: 10px; vertical-align: 4px; }
.hero-meta { margin-top: 6px; font-size: 13px; color: #c9c9c9; }
.hero-actions { display: flex; align-items: center; gap: 8px; margin-top: 16px; }
.hero-summary { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9; max-width: 760px; }
.genre-chip:hover { background: rgba(3, 169, 244, 0.3); color: #fff; }

.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 2px; }
.section-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); margin-bottom: 10px; }

.season-row {
  display: flex; align-items: center; gap: 14px;
  padding: 8px; border-radius: 8px; cursor: pointer;
}
.season-row:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.season-row.open { background: rgba(var(--v-theme-on-surface), 0.09); }
.season-cover {
  width: 56px; height: 84px; flex: none;
  border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface));
  cursor: pointer;
}
.season-cover:hover { outline: 2px solid #03a9f4; outline-offset: -2px; }
.season-cover img { width: 100%; height: 100%; object-fit: cover; display: block; }
.season-main { flex: 1; min-width: 0; }
.season-title { font-size: 14.5px; }
.season-sub { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.season-go { opacity: 0.7; }
.season-go:hover { opacity: 1; color: #03a9f4; }
.season-overview {
  font-size: 12px; color: #8f8f8f; margin-top: 2px;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}

/* season you don't have yet: at a glance — red border, badge, dimmed poster;
   no playing, but Seerr gets you out of the tight spot */
.season-row.missing { border-left: 3px solid rgba(229, 57, 53, 0.7); }
.season-cover.missing-cover { outline: 2px solid #e53935; outline-offset: -2px; }
.season-cover.missing-cover:hover { outline-color: #ef5350; }
.season-cover.missing-cover img { filter: grayscale(0.6) opacity(0.8); }
.missing-badge {
  display: inline-flex; align-items: center; gap: 4px;
  margin-left: 8px; vertical-align: 2px;
  font-size: 11px; font-weight: 600; color: #ff8a80;
  background: rgba(229, 57, 53, 0.16); border: 1px solid rgba(229, 57, 53, 0.5);
  border-radius: 6px; padding: 1px 7px;
}

/* episode panel of the expanded season: aligned after the cover */
.season-eps { padding: 4px 0 8px 70px; }
.ep-row {
  display: flex; gap: 16px; align-items: flex-start;
  padding: 8px; border-radius: 10px; cursor: pointer;
}
.ep-row:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.ep-still {
  position: relative; flex: none;
  width: 156px; aspect-ratio: 16 / 9;
  border-radius: 8px; overflow: hidden; background: rgb(var(--v-theme-surface));
}
.ep-still img { width: 100%; height: 100%; object-fit: cover; display: block; }
.ep-unseen {
  position: absolute; top: 6px; right: 6px;
  width: 8px; height: 8px; border-radius: 50%;
  background: #03a9f4; box-shadow: 0 0 6px rgba(3, 169, 244, 0.8);
}
.ep-seen { position: absolute; top: 4px; right: 4px; filter: drop-shadow(0 1px 3px #000); }
.watch-progress {
  position: absolute; left: 0; right: 0; bottom: 0; height: 4px;
  background: #ffffff40;
}
.watch-progress > div { height: 100%; background: #03a9f4; }
/* hover play: appears over the thumbnail and lets you pick the screen */
.ep-play {
  position: absolute; inset: 0; margin: auto; z-index: 2;
  width: 42px; height: 42px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.6); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.25);
  opacity: 0; transition: opacity 0.15s;
}
.ep-still:hover .ep-play { opacity: 1; }
.ep-play:hover { background: #03a9f4; }
/* on touch screens there is no hover: the play is always visible */
@media (hover: none) { .ep-play { opacity: 0.9; } }
.ep-main { flex: 1; min-width: 0; }
.ep-title { display: flex; align-items: baseline; gap: 8px; font-size: 14.5px; min-width: 0; }
.ep-num { color: rgba(var(--v-theme-on-surface), 0.62); font-variant-numeric: tabular-nums; flex: none; }
.ep-meta { margin-top: 2px; font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.ep-summary {
  margin-top: 4px; font-size: 13px; color: #b8b8b8; line-height: 1.45;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}
.eps-foot { padding: 2px 8px 0; }
.eps-link {
  font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); cursor: pointer;
}
.eps-link:hover { color: #03a9f4; }

@media (max-width: 700px) {
  .season-eps { padding-left: 8px; }
  .ep-still { width: 110px; }
  .ep-summary { display: none; }
}

.rec-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(150px, 46vw), 1fr));
  gap: 18px 14px;
}
.rec-card { cursor: pointer; min-width: 0; }
.rec-img {
  position: relative;
  aspect-ratio: 2 / 3; border-radius: 8px; overflow: hidden;
  background: rgb(var(--v-theme-surface)); transition: transform 0.15s, box-shadow 0.15s;
}
.rec-img.owned { outline: 2px solid #4caf50; outline-offset: -2px; }
/* fine ownership frames: purple = halfway (seasons missing),
   red = complete but the series ended/was canceled */
.rec-img.ongoing { outline-color: #2196f3; }
.rec-img.partial { outline-color: #7c4dff; }
.rec-img.canceled { outline-color: #ff9800; }
.rec-img.dead-partial { outline-color: #ef5350; }
.rec-owned {
  position: absolute; left: 0; right: 0; bottom: 0; z-index: 2;
  display: flex; align-items: center; gap: 4px;
  padding: 3px 6px; font-size: 11px; font-weight: 600; color: #fff;
  background: rgba(46, 125, 50, 0.92);
}
.rec-card:hover .rec-img {
  transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.rec-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.rec-title { margin-top: 8px; font-size: 13.5px; }
.rec-year { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }

.provider-list { border-top: 1px solid rgba(var(--v-theme-on-surface), 0.12); }
.provider-row {
  display: flex; gap: 16px; align-items: flex-start;
  padding: 14px 8px; border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.12);
}
.provider-icon { color: rgba(var(--v-theme-on-surface), 0.62); margin-top: 2px; }
.provider-main { min-width: 0; }
.provider-title { font-size: 14px; }
.provider-uri {
  font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); word-break: break-all;
  text-decoration: none;
}
a.provider-uri:hover { color: #03a9f4; }

@media (max-width: 700px) {
  .hero-body { flex-direction: column; align-items: flex-start; gap: 16px; padding: 20px; }
  .hero-poster { width: 130px; }
}

.hero-ratings { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 12px; }
.rating-chip {
  display: inline-flex; align-items: center; gap: 6px;
  background: rgba(0, 0, 0, 0.45); border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 8px; padding: 4px 10px; font-size: 13px;
  color: inherit; text-decoration: none;
}
a.rating-chip:hover { border-color: #03a9f4; color: #fff; }
.rating-chip b { font-size: 14px; }
.rating-sub { color: rgba(var(--v-theme-on-surface), 0.62); font-size: 11.5px; }
.back-btn {
  position: absolute; top: 14px; left: 14px; z-index: 3;
  width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18);
  transition: background 0.15s;
}
.back-btn:hover { background: rgba(0, 0, 0, 0.8); }
.rt-badge {
  display: inline-flex; align-items: center; gap: 3px; margin-left: 8px;
  font-size: 12px; font-weight: 600; color: #e8e8e8;
  background: rgba(0, 0, 0, 0.35); border-radius: 6px; padding: 1px 6px;
}
</style>
