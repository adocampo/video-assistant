<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import { toolbarCrumb, crumbs } from '../lib/toolbar'
import { useSeriesState } from '../lib/libstate'
import { whereMine } from '../lib/where'
import { recOpen, recMarks } from '../lib/recroute'
import { plexKey, fileKey, watchOf, seenFor, resumeAt, progressPct,
         bulkWatch, markSeen, markUnseen } from '../lib/watch'
import { players, playerIcon, playOn } from '../lib/players'
import { destinosDisponibles } from '../lib/destinos'
import { gsettings } from '../lib/settings'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import DetailShell from '../components/DetailShell.vue'
import BrandIcon from '../components/BrandIcon.vue'

// The series detail: the Plex card, wearing the ONE detail template
// (DetailShell) like every other source — hero, cast, season list, related
// titles and provider details all come from the shell; what stays here is
// the Plex logic: seasons enriched with TMDB, missing seasons with their
// Seerr request, per-season RT badges, quick play and the watch marks.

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

// --- trailer in the hero: a Plex series carries its own TMDB id, so the
// trailer comes from the same endpoint the TMDB card uses (owner, 20-dic).
// TMDB has none → no button on the hero.
const trailer = ref(null)
let trailerGen = 0
watch(tmdbId, async (id) => {
  const gen = ++trailerGen
  trailer.value = null
  if (!id) return
  const r = await api.get(`/api/tmdb/tv/${id}/trailer`,
                          { lang: locale.value }).catch(() => null)
  if (gen !== trailerGen) return
  trailer.value = r?.yt ? { key: r.yt, name: r.name || '' } : null
}, { immediate: true })
// the theme song rides with the trailer (mode "theme"): the core's guarded
// iTunes probe, {} when nothing trustworthy matches
const themeSong = ref(null)
const themePending = ref(false)
let themeGen = 0
watch(tmdbId, async (id) => {
  const gen = ++themeGen
  themeSong.value = null
  themePending.value = !!id
  if (!id) return
  const r = await api.get(`/api/tmdb/tv/${id}/theme`).catch(() => null)
  if (gen !== themeGen) return
  themeSong.value = r?.url ? { url: r.url, title: r.title || '', artist: r.artist || '' } : null
  themePending.value = false
}, { immediate: true })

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
const titleChips = computed(() =>
  deadStatus.value
    ? [{ icon: deadStatus.value.icon, color: deadStatus.value.color,
         label: t(`tmdbd.status.${deadStatus.value.key}`) }]
    : [])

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
// what a missing episode of a season you DO have is: Seerr knows the season
// asked for and not yet delivered (lila, en descarga); anything else simply
// isn't yours (rojo). Per-episode download state is Sonarr's private knowledge
// — the owner, 2-ene: «marcar los que están siendo descargados en lila, o si
// no se puede… rojo los que no se tengan» — so the colour rides the season.
function wantState(n) {
  const s = seerr.value
  if (s.whole) return 'downloading'
  const q = (s.seasons || {})[n]
  return q && !q.available ? 'downloading' : 'absent'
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
  // the Plex row only exists when the copy really lives in Plex: a
  // Dispatcharr virtual library has no ratingKey to point at, and the
  // local id dressed as a plex:// uri was a lie with a «?» for a server
  // (owner, 20-dic). The honest library:// row stays; TMDB rides below.
  if (l && l.source_kind === 'plex') {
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
      whereMine(recs.value.map((r) => ({ kind: 'tv', tmdb_id: r.tmdb_id })))
        .then((w) => { recsWhere.value = w }).catch(() => {})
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
  } catch { /* what to do */ } finally { playBusy.value = false }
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

// --- expandable seasons (the shell's SeasonList): click on the row → the
// chapters come out right here; click on the photo → the season's page.
// Episodes are fetched the first time each season opens and stay cached
const openSeasons = ref(new Set())
const epsOf = ref({})        // season ratingKey → episodes
const epBusy = ref('')
const tmdbSeasons = ref({})  // season number → TMDB data (stills, synopsis)
const quickBusy = ref('')    // episode being quick-played
// the central filter (§V4.2): Plex episodes carry no DRM knowledge, so every
// destination stays selectable and the backend keeps the last word
const destinos = computed(() => destinosDisponibles(players.value, null))

// the missing seasons have no ratingKey: they expand with a pseudokey
// and their episodes come from TMDB (already cached in tmdbSeasons)
const sKey = (s) => String(s.missing ? `tmdb-s${s.n}` : s.ratingKey)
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
    epBusy.value = sKey(s)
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

// "in your library" badge of the related titles: we ask about all the
// tmdb_ids in one go (the server answers from its index, without searching
// Plex by title: exact match by guid, not the fuzzy blunder of before)
const inLib = ref({})
const recsWhere = ref({})   // "tv:id" → streams on one of my services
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

// related title you already have → your detail; one on your services → the
// plugin's ficha straight; the one you don't → TMDB detail (synopsis,
// seasons, ratings and the request button via Seerr if you have it)
async function openRelated(r) {
  const hit = inLib.value[`tv:${r.tmdb_id}`]
  if (await recOpen({ kind: 'tv', tmdb_id: r.tmdb_id, title: r.title, year: r.year },
                    hit, recsWhere.value[`tv:${r.tmdb_id}`], router))
    return
  // in a section not registered (library_id null) there's no own detail:
  // the TMDB detail says so and offers to add that library
  router.push(`/tmdb/tv/${r.tmdb_id}`)
}

// ── the normalized rows the shell's SeasonList wears ────────────────────────
// season row: cover, title, sub line (year · episodes) and the TMDB
// synopsis; the RT badges, the Seerr button and the watch mark ride in the
// season-extra slot (they are Plex furniture, not part of the template)
const seasonRowsShell = computed(() => seasonRows.value.map((s) => ({
  key: sKey(s),
  n: s.n,
  missing: !!s.missing,
  open: isExpanded(s),
  title: s.missing
    ? (s.ts?.title || t('series.seasonN', { n: s.n }))
    : s.title,
  sub: [
    t('series.seasonN', { n: s.n }),
    s.missing ? (s.ts?.air_date || '').slice(0, 4) : (s.year || (s.ts?.air_date || '').slice(0, 4)),
    // a half-downloaded season must not read as complete (owner, 2-ene):
    // TMDB's count is the truth Plex hasn't caught up with yet
    s.leafCount && s.ts?.episode_count > s.leafCount
      ? t('series.episodesOf', { have: s.leafCount, n: s.ts.episode_count })
      : (s.leafCount ? t('series.episodesN', { n: s.leafCount })
         : (s.ts?.episode_count ? t('series.episodesN', { n: s.ts.episode_count }) : '')),
  ].filter(Boolean).join(' · '),
  summary: s.ts?.overview || '',
  poster: s.missing
    ? (s.ts?.poster || '')
    : (s.thumb ? imgUrl(libId.value, s.thumb) : (s.ts?.poster || '')),
  raw: s,
})))

// the episodes of each expanded season: yours (Plex, with the watch marks)
// or the TMDB preview of the ones you don't have yet (nobody plays those)
const epsOfShell = computed(() => {
  const out = {}
  for (const s of seasonRows.value) {
    const key = sKey(s)
    if (s.missing) {
      out[key] = (tmdbSeasons.value[s.n]?.episodes || []).map((e) => ({
        key: `tmdb-${s.n}-${e.episode}`,
        num: e.episode,
        title: e.title,
        thumb: e.still || '',
        meta: [e.air_date, e.runtime ? t('tmdbd.runtimeMin', { n: e.runtime }) : '']
          .filter(Boolean).join(' · '),
        summary: e.overview || '',
        seen: null, pct: 0, missing: true,
      }))
      continue
    }
    // a season you have is not necessarily a season you HAVE: TMDB's list is
    // walked and every episode Plex lacks joins the row marked (lila while
    // Seerr is fetching the season, rojo otherwise) — owner, 2-ene: «deberían
    // salir todos los capítulos de la temporada»
    const plex = (epsOf.value[s.ratingKey] || []).map((e) => ({
      key: String(e.ratingKey),
      num: e.index,
      title: e.title,
      thumb: epStill(e, s.n)?.url || '',
      meta: [epAir(e, s.n), fmtDuration(e.duration)].filter(Boolean).join(' · '),
      summary: epSummary(e, s.n),
      seen: epSeen(e), pct: epPct(e),
      raw: e,
    }))
    const tEps = tmdbSeasons.value[s.n]?.episodes || []
    if (!tEps.length) { out[key] = plex; continue }
    const mine = new Map(plex.map((r) => [r.num, r]))
    const merged = []
    for (const e of tEps) {
      const own = mine.get(e.episode)
      if (own) { mine.delete(e.episode); merged.push(own); continue }
      merged.push({
        key: `tmdb-${s.n}-${e.episode}`,
        num: e.episode,
        title: e.title,
        thumb: e.still || '',
        meta: [e.air_date, e.runtime ? t('tmdbd.runtimeMin', { n: e.runtime }) : '']
          .filter(Boolean).join(' · '),
        summary: e.overview || '',
        seen: null, pct: 0, missing: true, want: wantState(s.n),
      })
    }
    merged.push(...mine.values())   // Plex extras TMDB doesn't know about
    merged.sort((a, b) => (a.num || 0) - (b.num || 0))
    out[key] = merged
  }
  return out
})
function onEpRow(row, season) {
  if (season?.raw?.missing || row?.missing) return   // previews don't open
  openEp(row.raw)
}

// related titles through the shell's recs grid: the ownership band and the
// fine frame (airing/partial/canceled) travel on each row, and the cyan
// frame + service chip wherever a service of the house carries it
const recRows = computed(() => recs.value.map((r) => {
  const own = inLib.value[`tv:${r.tmdb_id}`]
  const marks = recMarks(own, recsWhere.value[`tv:${r.tmdb_id}`])
  return {
    ...r,
    owned: !!own,
    ownedText: halfOwned(r.tmdb_id)
      ? t('series.partiallyDownloaded') : t('series.inLibrary'),
    ownedIcon: halfOwned(r.tmdb_id) ? 'mdi-download' : 'mdi-check-circle',
    cls: { ...frameClass(r.tmdb_id), ...marks.cls },
    svc: marks.svc,
  }
}))
</script>

<template>
  <DetailShell v-if="show"
               page :open="true" :loading="loading"
               :hero-bg="heroBg" :poster="poster" poster-icon="mdi-television-classic"
               :trailer="trailer"
               :theme-song="themeSong" :theme-pending="themePending"
               :title="show.title" :provider="libInfo?.source_kind || 'other'"
               :title-chips="titleChips" :meta-line="metaLine"
               :genres="genres" :summary="show.summary || tmdb?.overview"
               :cast="tmdb?.cast || []" :has-actions="true"
               :seasons="seasonRowsShell" :eps-of="epsOfShell"
               :eps-busy="epBusy" :seasons-sub="seasonsSub"
               :seasons-fallback="poster || heroBg"
               :recs="recRows" :recs-title="t('detail.similarSeries')"
               :recs-sub="recs.length ? t('series.relatedFrom') : ''"
               :recs-owned-label="t('series.inLibrary')"
               @close="goBack" @genre="goGenre"
               @season-toggle="toggleSeasonOpen($event.raw)"
               @season-open="openSeason($event.raw)"
               @episode="onEpRow"
               @open-rec="openRelated($event)">
    <template #ratings>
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
    </template>

    <template #actions>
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
    </template>

    <!-- canceled + halfway: the missing seasons are never going to air;
         better to say so here than to expect too much -->
    <template #extra>
      <v-alert v-if="deadStatus?.key === 'canceled' && missingCount"
               type="error" variant="tonal" density="compact"
               icon="mdi-close-octagon" class="mt-3">
        {{ t('series.canceledNever') }}
      </v-alert>
    </template>

    <!-- Plex furniture on the season row: RT badges, the Seerr request for
         the seasons you don't have, and the watch mark for the ones you do -->
    <template #season-extra="{ season }">
      <!-- one flex:none wrapper: without it the row lets the extras squeeze
           the title column to one letter per line on a phone (owner's
           photo, 2-ene: «el texto se descuajerinja») -->
      <span class="se-extra">
      <template v-if="season.raw">
        <span v-if="rtS[season.n]?.tomato" class="rt-badge"
              :title="`Tomatometer${rtS[season.n].avg ? ' · ' + rtS[season.n].avg + '/10' : ''}`">
          <BrandIcon brand="rt" :size="12" /> {{ rtS[season.n].tomato }}%
        </span>
        <span v-if="rtS[season.n]?.pop" class="rt-badge" title="Popcornmeter">
          <v-icon size="13" color="#f5c518">mdi-popcorn</v-icon>
          {{ rtS[season.n].pop }}%
        </span>
      </template>
      <v-chip v-if="season.missing && seasonRequested(season.n)" size="small"
              variant="tonal" color="success" :title="t('tmdbd.alreadyRequested')">
        <v-icon size="13" class="me-1">mdi-check-circle</v-icon>{{ t('tmdbd.requestedNow') }}
      </v-chip>
      <v-btn v-else-if="season.missing && seerr.configured" size="small"
             variant="tonal" color="primary" class="se-req" :loading="seerrBusy === season.n"
             :title="t('series.requestSeason')" @click.stop="requestSeason(season.raw)">
        <v-icon size="15" class="me-1">mdi-download</v-icon>{{ t('tmdbd.request') }}
      </v-btn>
      <!-- a season you DO have can still be incomplete (Radarr kept 3 of 10
           episodes), and «available» on Seerr may be the provider's copy
           while the owner wants it on their own shelves (2-ene): the same
           «Pedir» button the missing seasons wear, on every season row
           without a request standing -->
      <v-btn v-if="!season.missing && seerr.configured && !seasonRequested(season.n)"
             size="small" variant="tonal" color="primary" class="se-req"
             :loading="seerrBusy === season.n"
             :title="t('series.requestSeason')" @click.stop="requestSeason(season.raw)">
        <v-icon size="15" class="me-1">mdi-download</v-icon>{{ t('tmdbd.request') }}
      </v-btn>
      <v-btn v-if="!season.missing" icon size="small" variant="text"
             :title="t(seasonSeen(season.raw) ? 'play.markUnseen' : 'play.markSeen')"
             :loading="seasonBusyKey === season.raw.ratingKey"
             @click.stop="toggleSeason(season.raw)">
        <v-icon :color="seasonSeen(season.raw) ? 'success' : 'grey'" size="18">
          {{ seasonSeen(season.raw) ? 'mdi-eye' : 'mdi-eye-off-outline' }}
        </v-icon>
      </v-btn>
      </span>
    </template>

    <!-- hover play on the episode still: you pick the screen and it starts -->
    <template #episode-still="{ episode, season }">
      <!-- episode.raw guards the TMDB previews: the merged rows that Plex
           lacks have no raw and would crash the whole season list (2-ene:
           «al expandir la temporada 1 han desaparecido todas las temporadas») -->
      <v-menu v-if="players.length && episode.raw && !season.raw?.missing" :offset="4"
              location="top start">
        <template #activator="{ props: pp }">
          <button v-bind="pp" class="ep-play" :title="t('play.playOn')"
                  @click.stop>
            <v-icon v-if="quickBusy === episode.raw.ratingKey" :size="22"
                    icon="mdi-loading" spin />
            <v-icon v-else :size="22">mdi-play</v-icon>
          </button>
        </template>
        <v-list density="compact" min-width="200" class="py-1">
          <v-list-item v-for="d in destinos" :key="d.p.id"
                       :prepend-icon="playerIcon(d.p)"
                       :disabled="quickBusy === episode.raw.ratingKey || !d.ok"
                       @click.stop="d.ok && quickPlay(season.raw, episode.raw, d.p)">
            <v-list-item-title>{{ d.p.name }}</v-list-item-title>
            <v-list-item-subtitle>{{ d.p.profile }}</v-list-item-subtitle>
          </v-list-item>
        </v-list>
      </v-menu>
    </template>

    <!-- the single watched/unwatched of the chapter -->
    <template #episode-extra="{ episode, season }">
      <v-btn v-if="episode.raw && !season.raw?.missing" icon size="x-small" variant="text"
             :title="t(epSeen(episode.raw) ? 'play.markUnseen' : 'play.markSeen')"
             @click.stop="toggleEp(season.raw, episode.raw)">
        <v-icon size="17" :color="epSeen(episode.raw) ? 'success' : 'grey'">
          {{ epSeen(episode.raw) ? 'mdi-eye' : 'mdi-eye-off-outline' }}
        </v-icon>
      </v-btn>
    </template>

    <!-- the way to the season's own page, from inside the expansion -->
    <template #season-foot="{ season }">
      <div v-if="!season.missing" class="eps-foot">
        <span class="eps-link" @click="openSeason(season.raw)">
          <v-icon size="14" class="mr-1">mdi-open-in-page</v-icon>
          {{ t('series.viewSeason') }}
        </span>
      </div>
    </template>

    <!-- where each piece of data comes from -->
    <template #after>
      <div class="page-body provider-section">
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
      </div>
    </template>
  </DetailShell>

  <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
    {{ t('browse.empty') }}
  </div>

  <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
</template>

<style scoped>
/* the season row's extras keep their own width (the title column shrinks
   first — on a phone that meant one letter per line, owner 2-ene); on
   narrow screens the row itself breaks: text above, buttons below */
.se-extra { display: inline-flex; align-items: center; gap: 8px; flex: none; }
@media (max-width: 959px) {
  .se-extra { gap: 6px; }
}
/* styles of the slot content: they travel with this caller because the slot
   is compiled here (ratings, the RT badges, the quick-play button, the
   season foot and the provider list). section-head is duplicated from the
   shell: the provider block uses it */
.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 2px; }
.page-body { padding: 0; }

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
.rt-badge {
  display: inline-flex; align-items: center; gap: 3px; margin-left: 8px;
  font-size: 12px; font-weight: 600; color: #e8e8e8;
  background: rgba(0, 0, 0, 0.35); border-radius: 6px; padding: 1px 6px;
}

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

.eps-foot { padding: 2px 8px 0; }
.eps-link {
  font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); cursor: pointer;
}
.eps-link:hover { color: #03a9f4; }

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
</style>
