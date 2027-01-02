<script setup>
// Full-screen TMDB detail (route /tmdb/:kind/:tmdbId): what opens when you
// click a recommendation you DON'T have in libraries. Synopsis, series state
// (airing / ended / canceled / waiting for a season), seasons with episodes,
// ratings (TMDB always; IMDb and RT if there's an OMDb key) and, with Seerr
// configured, a jump to its detail on Seerr. It also serves, via props, as
// the body of an airing's detail (AiringView): then the route is /airing/…
// and the channel band with its button goes on top.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { gsettings } from '../lib/settings'
import { toolbarTitle, toolbarIcon, crumbs } from '../lib/toolbar'
import { useSeriesState } from '../lib/libstate'
import BrandIcon from '../components/BrandIcon.vue'
import ChannelPlayButton from '../components/ChannelPlayButton.vue'
import CastRow from '../components/CastRow.vue'
import HeroTrailer from '../components/HeroTrailer.vue'
import HeroThemeSong from '../components/HeroThemeSong.vue'
import { heroAuto, heroPlan, userActivated } from '../lib/trailer'
import { whereFor, whereOpen, wherePkgKey, whereMine as whereMineScan, whereDistinct } from '../lib/where'
import { recOpen } from '../lib/recroute'

const props = defineProps({
  kind: String,               // 'movie' | 'tv'; without props the params rule
  tmdbId: [String, Number],
  airing: Object,             // airing (program + channel): band + put-on button
  episode: Object,            // TMDB detail of the episode if the EPG identifies it
})

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()

const kind = computed(() => (props.kind || route.params.kind) === 'movie'
  ? 'movie' : 'tv')
const tmdbId = computed(() => Number(props.tmdbId ?? route.params.tmdbId))

const d = ref(null)
const ratings = ref({})
const inLib = ref(null)        // {library_id, ratingKey} if you already have it;
                               // library_id null if it's in Plex without being registered
const addingLib = ref(false)
const seerr = ref({ configured: false, requested: false })
// «Otras formas de ver» (owner, 27-dic): where the title streams in the
// configured country; the ones with a VA plugin become one-click jumps into
// the plugin (the rest are honest logos: «the world has it», not «you can»).
const where = ref([])
const whereBusy = ref(false)
const whereMine = computed(() => whereDistinct(where.value))
const loading = ref(true)
const failed = ref(false)   // the detail didn't load (TMDB stayed quiet): error with retry
const openSeason = ref(null)   // number of the expanded season
const seasonEps = ref({})      // n → TMDB episodes
// seasons I have in my library: { n: ratingKey } if the series is registered;
// the TMDB detail (the airing one) marks them and jumps to them
const libSeasons = ref(null)
const libState = useSeriesState()
// do you have it… but only half? The band then says "Partially downloaded"
// instead of "In your library" (the frame already shouts it)
const halfOwned = (id) => libState.states[id]?.complete === false
// frame color at a glance: blue up to date (waiting for a season),
// purple if some are missing, green if ended and complete, orange if canceled
// while you had it complete, red if canceled with seasons that may never air
function frameClass(id) {
  const st = libState.states[id]
  if (!st) return {}
  if (st.state === 'canceled') return { canceled: st.complete, 'dead-partial': !st.complete }
  if (st.state === 'airing') return { ongoing: st.complete, partial: !st.complete }
  return { partial: !st.complete }   // ended: complete is the usual green
}
const recs = ref([])           // related titles (TMDB)
const recsIn = ref({})         // tmdb_id → copy in library
const recsWhere = ref({})      // "kind:id" → streams on one of my services

// Trailer: TMDB publishes the YouTube id and it plays RIGHT HERE, as the
// hero — the same header behavior as every other ficha (owner, 20-dic: the
// send-to-another-screen route is gone; the request button is untouched).
// No trailer, no button (never a ghost). The global switches (heroAuto +
// the per-source sound + the fallback, Settings → Interface) decide what
// starts by itself when the card opens — the same heroPlan the DetailShell
// wears, so Plex, plugins and this card obey them identically (owner,
// 21-dic: this card wears the SAME hero buttons as the others: reel +
// music note, no old blue Trailer action). The theme song rides with the
// trailer call (the core's guarded iTunes probe, {} when nothing matches).
const trailer = ref(null)        // {key, name} | null
const themeSong = ref(null)      // {url, title, artist} | null
const themePending = ref(false)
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
// the user closed the hero's voice by hand: after a manual close the
// autoplay stays quiet for this title — fanart and the buttons, no ambush
// replay (owner, 2-ene)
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
  if (trailerOn.value || themeOn.value) return
  if (heroClosed.value) return
  if (heroAuto(gsettings.value.heroAuto) === 'theme' && themePending.value) return
  const plan = heroPlan(heroCfg(), {
    hasTrailer: !!trailer.value?.key,
    hasTheme: !!themeSong.value?.url,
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
watch(() => [kind.value, tmdbId.value], () => {
  trailerOn.value = false
  themeOn.value = false
  heroClosed.value = false
  maybeAutoplay()
})
watch(() => [trailer.value?.key, themeSong.value?.url, themePending.value,
             gsettings.value.heroAuto, gsettings.value.heroTrailerSound,
             gsettings.value.heroThemeSound, gsettings.value.heroFallback],
  () => maybeAutoplay())

const isTv = computed(() => kind.value === 'tv')
// title and icon from the first frame: the meta of the /tmdb/… route says
// "Discover", but what's about to be seen is a series or a movie (or an
// airing's band). Careful: Vue runs the old view's `unmounted` AFTER the new
// one's setup (it's a post-render effect), so the cleanup only erases what
// is still its own: otherwise it would wipe the title the new view just set
// and the meta (Discover) would peek back
let myTitle = ''
let myIcon = ''
let myCrumbs = []
let disposed = false
watch([kind, () => props.airing], () => {
  myTitle = toolbarTitle.value = props.airing ? t('guide.title')
                                : t(isTv.value ? 'nav.shows' : 'nav.movies')
  myIcon = toolbarIcon.value = props.airing || isTv.value ? 'tv-minimal' : 'clapperboard'
}, { immediate: true })
// detail of this title on Seerr: request from there, it knows which quality
// to request from you and whom to talk to; here we only take the user to the door
const seerrHref = computed(() => {
  const base = (gsettings.value.seerrUrl || '').replace(/\/+$/, '')
  if (!base || !seerr.value.configured) return ''
  return `${base}/${isTv.value ? 'tv' : 'movie'}/${tmdbId.value}`
})
function goBack() {
  // the usual arrow: if there's history, back; if not, to the list
  if (window.history.state?.back) router.back()
  else if (props.airing) router.push(guideTo)
  else router.push(isTv.value ? '/series' : '/movies')
}
const guideTo = `/browse/darr/${props.airing?.src_id}/guide`
// live clock for the live indicator and the countdown of the airing band
const nowT = ref(Date.now())
let tickT = null
// airing band: when, live and put-on button
const hm = (iso) => (iso ? new Date(iso).toLocaleTimeString(locale.value,
  { hour: '2-digit', minute: '2-digit' }) : '')
const airWhen = computed(() => {
  const a = props.airing
  if (!a) return ''
  const d = new Date(a.start).toLocaleDateString(locale.value,
    { weekday: 'short', day: 'numeric', month: 'short' })
  return `${d} · ${hm(a.start)} – ${hm(a.end)}`
})
const airLive = computed(() => {
  const a = props.airing
  if (!a) return false
  const n = nowT.value
  return new Date(a.start).getTime() <= n && n < new Date(a.end).getTime()
})
// countdown: the put-on button only makes sense while live; until then,
// a notice of how long is left (DVR recording is a TODO)
const airStartsIn = computed(() => {
  const a = props.airing
  if (!a) return ''
  const mins = Math.round((new Date(a.start).getTime() - nowT.value) / 60000)
  if (mins <= 0 || mins >= 24 * 60) return ''
  return mins < 60
    ? t('airing.inMin', { n: mins })
    : t('airing.inHour', { h: Math.floor(mins / 60), m: mins % 60 })
})
const airTE = computed(() => {
  const a = props.airing
  if (!a) return ''
  if (a.season && a.episode) return `T${a.season} · E${a.episode}`
  return a.season ? `T${a.season}` : (a.episode ? `E${a.episode}` : '')
})
// episode title: TMDB's if there is one (cleaner), otherwise the EPG's
const epTitle = computed(() => props.episode?.title || props.airing?.sub_title || '')
// synopsis: the episode's rules (TMDB or EPG); the series' one is seen via TMDB
const epOverview = computed(() =>
  props.episode?.overview || props.airing?.description || '')
const heroBg = computed(() => d.value?.backdrop || '')
const metaLine = computed(() => {
  const x = d.value || {}
  const bits = []
  if (x.year) bits.push(x.year)
  if (isTv.value) {
    if (x.n_seasons) bits.push(t('series.seasonsN', { n: x.n_seasons }))
    if (x.n_episodes) bits.push(t('series.episodesN', { n: x.n_episodes }))
  }
  if (x.runtime) bits.push(t('tmdbd.runtimeMin', { n: x.runtime }))
  if (x.creators?.length) bits.push(x.creators.join(', '))
  else if (x.director) bits.push(x.director)
  return bits.filter(Boolean).join(' · ')
})

// series state: TMDB says "Returning Series" for both live ones and
// renewed-but-undated ones; the extra clue is the upcoming episode
const status = computed(() => {
  const s = d.value?.status || ''
  if (!isTv.value) return null
  if (s === 'Canceled') return { key: 'canceled', color: 'error', icon: 'mdi-close-octagon' }
  if (s === 'Ended') return { key: 'ended', color: 'grey', icon: 'mdi-check-decagram' }
  if (s === 'Planned' || s === 'In Production')
    return { key: 'producing', color: 'blue', icon: 'mdi-hammer-wrench' }
  if (d.value?.next_ep) return { key: 'airing', color: 'success', icon: 'mdi-broadcast' }
  if (d.value?.last_ep) return { key: 'waiting', color: 'amber', icon: 'mdi-hourglass-top' }
  return null
})

const ratingChips = computed(() => {
  const out = []
  const id = d.value?.imdb_id
  if (d.value?.rating)
    out.push({ brand: 'tmdb', label: 'TMDB',
               href: `https://www.themoviedb.org/${isTv.value ? 'tv' : 'movie'}/${tmdbId.value}`,
               score: Number(d.value.rating).toFixed(1),
               sub: d.value.vote_count ? t('tmdbd.votesN', { n: d.value.vote_count }) : '' })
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

async function loadSeason(n) {
  if (seasonEps.value[n]) return
  try {
    seasonEps.value[n] = await api.get(`/api/tmdb/tv/${tmdbId.value}/season/${n}`,
                                       { lang: locale.value })
  } catch { seasonEps.value[n] = { episodes: [] } }
}
function toggleSeason(n) {
  openSeason.value = openSeason.value === n ? null : n
  if (openSeason.value === n) loadSeason(n)
}
// local season: if I have it, the click goes to the library's detail
// (playable episodes); if not, the usual TMDB list expands
function goSeason(n) {
  const rk = libSeasons.value?.[n]
  if (rk && inLib.value?.library_id) {
    router.push(`/series/${inLib.value.library_id}/${inLib.value.ratingKey}/season/${rk}`)
    return
  }
  toggleSeason(n)
}
// { n: ratingKey } of the seasons in my library (null = not registered)
async function loadLibSeasons() {
  libSeasons.value = null
  const l = inLib.value
  if (!isTv.value || !l?.library_id || !l?.ratingKey) return
  try {
    const kids = await api.get(`/api/libraries/${l.library_id}/children/${l.ratingKey}`,
                               { lang: locale.value })
    const map = {}
    for (const s of kids) if (s.index != null) map[s.index] = String(s.ratingKey)
    if (!disposed) libSeasons.value = map
  } catch { /* no children: the detail stays as usual */ }
}

// a rec card: owned → its library ficha; on one of my services → the plugin's
// ficha straight (no TMDB detour); neither → the usual TMDB detail
const recSvc = (id) => {
  const k = `${kind.value}:${id}`
  return recsIn.value[k] ? null : (recsWhere.value[k] || [])[0] || null
}
async function goRec(r) {
  const k = `${kind.value}:${r.tmdb_id}`
  if (await recOpen({ kind: kind.value, tmdb_id: r.tmdb_id, title: r.title,
                      year: r.year }, recsIn.value[k], recsWhere.value[k], router))
    return
  router.push(`/tmdb/${kind.value}/${r.tmdb_id}`)
}

// one click on a service logo: the core searches the title in the plugin
// that fronts that service and we land on its ficha; if the catalogs drifted
// (the plugin doesn't carry what TMDB says) the ficha says so and stays put
// — the search tab is not the honest stop, it is the noisy one (owner, 28-dic)
async function openWhere(s) {
  whereBusy.value = true
  try {
    const r = await whereOpen(kind.value, tmdbId.value, s.provider_id,
                              d.value?.title || '', d.value?.year || '')
    const f = r?.found
    if (f) {
      const q = { ref: f.ref, title: f.title }
      if (f.poster) q.poster = f.poster
      router.push({ path: `/plugin-ficha/${f.plugin_id}/${f.provider}`, query: q })
      return
    }
    window.dispatchEvent(new CustomEvent('vass:toast', { detail: t('where.gone', {
      title: d.value?.title || '', service: s.name || s.provider_id,
    }) }))
  } finally { whereBusy.value = false }
}

// Popcornmeter and Tomatometer per season: RT is scraped one by one, in
// batches of three so as not to bombard them; each row fills in as it arrives.
const rtS = ref({})   // n → {tomato, avg, pop}
async function loadRtSeasons() {
  rtS.value = {}
  if (!isTv.value || !ratings.value.rt?.url) return
  const queue = (d.value?.seasons || [])
    .map((s) => s.season).filter((n) => n > 0)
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

async function load() {
  loading.value = true
  failed.value = false
  d.value = null
  ratings.value = {}
  inLib.value = null
  seerr.value = { configured: false, requested: false }
  openSeason.value = null
  seasonEps.value = {}
  libSeasons.value = null
  recs.value = []
  recsIn.value = {}
  recsWhere.value = {}
  trailer.value = null
  // the trailer rides whenever TMDB has one: it plays in this card's own
  // hero (the 20-dic unification), so no plugin has to declare anything and
  // it doesn't wait for the rest of the detail to arrive. The language of
  // the interface picks it (official in the locale → English → any).
  api.get(`/api/tmdb/${kind.value}/${tmdbId.value}/trailer`, { lang: locale.value })
    .then((tr) => {
      if (!disposed) trailer.value = tr?.yt ? { key: tr.yt, name: tr.name || '' } : null
    })
    .catch(() => {})
  // the theme song rides with it (mode "theme"): the core's guarded iTunes
  // probe, {} when nothing trustworthy matches
  themeSong.value = null
  themePending.value = true
  api.get(`/api/tmdb/${kind.value}/${tmdbId.value}/theme`)
    .then((th) => {
      if (disposed) return
      themeSong.value = th?.url
        ? { url: th.url, title: th.title || '', artist: th.artist || '' } : null
      themePending.value = false
    })
    .catch(() => { if (!disposed) themePending.value = false })
  const lang = locale.value
  try {
    const path = isTv.value ? `/api/tmdb/tv/${tmdbId.value}`
                            : `/api/tmdb/movie/${tmdbId.value}`
    const [det, rat, libs, se, rec] = await Promise.all([
      api.get(path, { lang }),
      api.get(`/api/tmdb/ratings/${kind.value}/${tmdbId.value}`,
              { lang }).catch(() => ({})),
      api.get('/api/inlibrary',
              isTv.value ? { tv: tmdbId.value } : { movie: tmdbId.value })
        .catch(() => ({})),
      api.get('/api/seerr/status',
              { kind: kind.value, tmdb_id: tmdbId.value }).catch(() => ({})),
      api.get(`/api/tmdb/${kind.value}/${tmdbId.value}/recommendations`,
              { lang }).catch(() => []),
    ])
    if (!det) throw new Error('empty detail')   // 200 with an empty body: it's
    d.value = det                              // not a "does not exist", it's a failure
    ratings.value = rat || {}
    inLib.value = libs[`${kind.value}:${tmdbId.value}`] || null
    seerr.value = se || { configured: false }
    recs.value = rec || []
    whereFor(kind.value, tmdbId.value)
      .then((s) => { if (!disposed) where.value = s })
    loadLibSeasons()
    if (isTv.value) libState.check([[tmdbId.value, inLib.value?.seasons]])
    if (recs.value.length)   // which of the related ones you already have (green band)
      api.get('/api/inlibrary',
              isTv.value ? { tv: recs.value.map((r) => r.tmdb_id).join(',') }
                         : { movie: recs.value.map((r) => r.tmdb_id).join(',') })
        .then((m) => {
          recsIn.value = m || {}
          if (isTv.value)
            libState.check(recs.value.map((r) =>
              [r.tmdb_id, recsIn.value[`tv:${r.tmdb_id}`]?.seasons]))
        }).catch(() => {})
      // and which stream on a service you have (cyan frame): the grid paints
      // first, the frames arrive after
      whereMineScan(recs.value.map((r) => ({ kind: kind.value, tmdb_id: r.tmdb_id })))
        .then((w) => { if (!disposed) recsWhere.value = w }).catch(() => {})
    // (title and icon were already set by the watch above, at mount)
    if (disposed) return
    myCrumbs = props.airing
      ? [{ title: t('guide.title'), to: guideTo }, { title: det?.title || '' }]
      : [{ title: t(isTv.value ? 'nav.shows' : 'nav.movies'),
          to: isTv.value ? '/series' : '/movies' }, { title: det?.title || '' }]
    crumbs.value = myCrumbs
    loadRtSeasons()   // the season badges arrive on their own
  } catch {
    d.value = null
    failed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(() => {
  load()
  if (props.airing)
    tickT = setInterval(() => { nowT.value = Date.now() }, 30000)
})
watch([kind, tmdbId], load)
onUnmounted(() => {
  disposed = true
  clearInterval(tickT)
  // I only erase what is still mine (see the title watch): the cleanup arrives
  // late by nature and must not knock down what the incoming view set
  if (toolbarTitle.value === myTitle) toolbarTitle.value = ''
  if (toolbarIcon.value === myIcon) toolbarIcon.value = ''
  if (crumbs.value === myCrumbs) crumbs.value = []
})

function openInLibrary() {
  const l = inLib.value
  if (!l) return
  const base = l.library_id !== undefined && isTv.value
    ? `/series/${l.library_id}/${l.ratingKey}`
    : `/movie/${l.library_id}/${l.ratingKey}`
  router.push(base)
}

// the request itself: POST /api/seerr/request (a series without seasons is
// the whole series; extras can carry seasons:[n] or episodes:[{season,
// episode}] — the owner, 2-ene: «poder solicitar la descarga de serie, de
// temporada o incluso de episodio»). Errors surface verbatim in the toast —
// Seerr's own words are the most useful ones. Without config the button
// doesn't hide: it says where to configure it (the owner's rule: no silent
// failures)
const requesting = ref(false)
async function requestMedia(extras = {}) {
  requesting.value = true
  try {
    await api.post('/api/seerr/request',
                   { kind: kind.value, tmdb_id: tmdbId.value, ...extras })
    seerr.value = await api.get('/api/seerr/status',
      { kind: kind.value, tmdb_id: tmdbId.value })
      .catch(() => ({ ...seerr.value, requested: true }))
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t('tmdbd.requestedNow') }))
  } catch (err) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t('tmdbd.requestFailed', { error: err.message || err }) }))
  } finally { requesting.value = false }
}
// the seasons the request menu offers: TMDB's own list, specials aside
const reqSeasons = computed(() =>
  (d.value?.seasons || []).filter((s) => (s.season ?? 0) >= 1))
// does a request already stand for this season (whole-series counts for all)?
// (episode-level requests don't exist on the Seerr wire — its MediaRequestBody
// only knows seasons; asking for one episode silently degrades to the season,
// so the UI never promises them — owner, 2-ene)
function seasonRequested(n) {
  const s = seerr.value
  return !!s.requested && (!!s.whole || !!(s.seasons || {})[n])
}
// the hero's «Pedida» only crowns the series when the WHOLE of it stands
// requested (owner, 2-ene: «he solicitado la primera temporada y me aparece
// como requested la serie completa»); a partial request rides as its own
// modest chip, and the menu stays open for the seasons still missing
const requestedSeasonCount = computed(() =>
  Object.keys(seerr.value.seasons || {}).length)
const heroWholeRequested = computed(() =>
  !!seerr.value.requested && (!isTv.value || !!seerr.value.whole))

// the web player speaking means the hero falls silent (owner, 2-ene:
// «la música se sigue escuchando cuando pongo un vídeo» — this view wears
// its own hero, so it answers the call too, not only the shell)
function silenceHero() {
  trailerOn.value = false
  themeOn.value = false
}
onMounted(() => window.addEventListener('vass:webplay', silenceHero))
onUnmounted(() => window.removeEventListener('vass:webplay', silenceHero))

// it's in Plex but in a section VASS hasn't registered: one click adds it
// and the detail repositions itself (play button right away)
const inLibHere = computed(() => !!(inLib.value && inLib.value.library_id != null))
const inLibPlex = computed(() => !!(inLib.value && inLib.value.library_id == null))
async function addSection() {
  if (!inLib.value?.ref) return
  addingLib.value = true
  try {
    await api.post('/api/plex/libraries', { refs: [inLib.value.ref] })
    await load()
  } catch { /* let the next load count it */ }
  finally { addingLib.value = false }
}

// genres lead to the house list filtered (TMDB titles match Plex's ones as-is
// in most cases)
function goGenre(g) {
  router.push({ path: isTv.value ? '/series' : '/movies', query: { genre: g } })
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <template v-if="d">
      <div class="hero">
        <div v-if="heroBg" class="hero-bg" :style="{ backgroundImage: `url(${heroBg})` }" />
        <!-- the trailer wears the backdrop's place while it plays, same as
             every other ficha's hero; the gradient rides over it -->
        <HeroTrailer v-if="trailerOn" :key="'t' + trailerSeq" :trailer="trailer"
                     :muted="trailerMuted"
                     :invite="trailerInvite" @close="stopTrailer" />
        <div class="hero-fade" />
        <!-- the theme song (heroAuto 'theme'): the backdrop stays, the tune
             rides on it — overlay controls and a music-note chip -->
        <HeroThemeSong v-if="themeOn && themeSong" :key="'h' + themeSeq" :song="themeSong"
                       :muted="themeMuted" :invite="themeInvite"
                       @close="stopTheme" @ended="themeEnded" />
        <div class="back-btn" :title="t('tmdbd.back')" @click="goBack">
          <v-icon size="22">mdi-arrow-left</v-icon>
        </div>
        <!-- airing band: channel, when and put-on button (compact, to the
             right of the back arrow; the cover goes in the hero) -->
        <div v-if="airing" class="air-bar">
          <div class="air-when">
            <b class="air-ch-name">
              {{ [airing.channel,
                  airing.number != null ? String(airing.number) : null
              ].filter(Boolean).join(' · ') }}
            </b>
            <span>{{ airWhen }}</span>
            <span v-if="airTE" class="air-te">{{ airTE }}</span>
            <span v-if="airLive" class="air-live">{{ t('tv.live') }}</span>
          </div>
          <v-spacer />
          <!-- live: put the channel on. If it's still to come: how long is left
               (DVR recording: TODO). If it already aired: nothing -->
          <ChannelPlayButton v-if="airLive" :src-id="airing.src_id"
                             :channel-id="airing.channel_id"
                             :channel-name="airing.channel" :subtitle="airing.title" />
          <span v-else-if="airStartsIn" class="air-soon" :title="airWhen">
            <v-icon size="14" class="me-1">mdi-clock-outline</v-icon>
            {{ airStartsIn }}
          </span>
        </div>
        <div class="hero-body">
          <div class="hero-poster">
            <img v-if="d.poster" :src="d.poster" :alt="d.title" />
            <div v-else class="poster-fallback"><v-icon size="40">mdi-image-outline</v-icon></div>
          </div>
          <div class="hero-info">
            <h1 class="hero-title">
              {{ d.title }}
              <v-chip v-if="status" size="small" variant="flat" :color="status.color"
                      class="status-chip" :title="d.status">
                <v-icon size="14" class="me-1">{{ status.icon }}</v-icon>
                {{ t('tmdbd.status.' + status.key) }}
              </v-chip>
            </h1>
            <div v-if="epTitle" class="hero-ep">{{ epTitle }}</div>
            <div class="hero-meta">{{ metaLine }}</div>
            <div class="hero-ratings">
              <a v-for="r in ratingChips" :key="r.label" class="rating-chip"
                 :href="r.href || undefined" target="_blank" rel="noopener"
                 :title="r.label">
                <BrandIcon :brand="r.brand" :size="15" />
                <b>{{ r.score }}</b>
                <span v-if="r.sub" class="rating-sub">{{ r.sub }}</span>
              </a>
              <a v-if="seerrHref" class="rating-chip" :href="seerrHref"
                 target="_blank" rel="noopener"
                 :title="t(seerr.requested ? 'tmdbd.alreadyRequested' : 'tmdbd.openInSeerr')">
                <BrandIcon brand="seerr" :size="17" />
                <v-icon v-if="seerr.requested" size="13" color="success">mdi-check</v-icon>
              </a>
            </div>
            <div class="hero-actions">
              <!-- the hero's own buttons, the SAME ones every other ficha
                   wears (owner, 21-dic: the old blue Trailer action is dead —
                   this card is no special case): the reel rolls the trailer
                   in place, the music note plays the tune. No trailer, no
                   reel; no tune, no note (never a ghost) -->
              <button v-if="trailer && !trailerOn" class="trailer-play"
                      :title="t('detail.trailer')" @click="startTrailer">
                <v-icon size="22">mdi-movie-roll</v-icon>
              </button>
              <button v-if="themeSong && !themeOn" class="trailer-play theme-play"
                      :title="t('detail.themePlay')" @click="startTheme">
                <v-icon size="22">mdi-music-note</v-icon>
              </button>
              <v-btn v-if="inLibHere" color="primary" variant="flat"
                     prepend-icon="mdi-play" @click="openInLibrary">
                {{ t(isTv ? 'tmdbd.openInLibrary' : 'tmdbd.play') }}
              </v-btn>
              <template v-else-if="inLibPlex">
                <v-icon color="success" size="17">mdi-check-circle</v-icon>
                <span class="hero-note">
                  {{ t('tmdbd.inPlexNotAdded', { section: inLib.section }) }}
                </span>
                <v-btn size="small" variant="tonal" color="success"
                       :loading="addingLib" @click="addSection">
                  {{ t('tmdbd.addSection') }}
                </v-btn>
              </template>
              <template v-else>
                <span class="hero-note">{{ t('tmdbd.notInLibrary') }}</span>
                <v-chip v-if="heroWholeRequested" size="small" variant="tonal"
                        color="success" :title="t('tmdbd.alreadyRequested')">
                  <v-icon size="14" class="me-1">mdi-check-circle</v-icon>
                  {{ t('tmdbd.requestedNow') }}
                </v-chip>
                <!-- series: the request opens a menu — the whole series or
                     one of its seasons (owner, 2-ene: «no solo de la serie
                     al completo»); movies keep the one-tap request. When
                     only some seasons stand requested the menu stays open
                     (there are seasons still missing) with a small chip
                     counting what's already asked for -->
                <template v-else-if="seerr.configured && isTv">
                  <v-chip v-if="requestedSeasonCount" size="small" variant="tonal"
                          color="info" :title="t('tmdbd.alreadyRequested')">
                    <v-icon size="14" class="me-1">mdi-check-circle</v-icon>
                    {{ t('tmdbd.requestedSeasonsN', { n: requestedSeasonCount }) }}
                  </v-chip>
                  <v-menu offset="y">
                  <template #activator="{ props: mp }">
                    <v-btn color="primary" variant="flat" v-bind="mp"
                           :loading="requesting"
                           prepend-icon="mdi-download">
                      {{ t('tmdbd.request') }}
                    </v-btn>
                  </template>
                  <v-list density="compact" max-height="340" width="240">
                    <v-list-item :title="t('tmdbd.requestWhole')"
                                 @click="requestMedia()" />
                    <template v-if="reqSeasons.length">
                      <v-divider />
                      <v-list-item v-for="s in reqSeasons" :key="s.season"
                                   :title="t('series.seasonN', { n: s.season })
                                           + (s.year ? ` · ${s.year}` : '')"
                                   @click="requestMedia({ seasons: [s.season] })" />
                    </template>
                  </v-list>
                  </v-menu>
                </template>
                <v-btn v-else-if="seerr.configured" color="primary" variant="flat"
                       prepend-icon="mdi-download" :loading="requesting"
                       @click="requestMedia()">
                  {{ t('tmdbd.request') }}
                </v-btn>
                <!-- no Seerr configured: say where, don't fail in silence -->
                <template v-else>
                  <v-btn size="small" variant="tonal" color="primary"
                         prepend-icon="mdi-cog-outline"
                         :title="t('tmdbd.seerrNotConfigured')"
                         @click="router.push('/settings/system/external')">
                    {{ t('tmdbd.configureSeerr') }}
                  </v-btn>
                  <span class="hero-note">{{ t('tmdbd.seerrNotConfigured') }}</span>
                </template>
              </template>
            </div>
            <!-- «Otras formas de ver»: services of the configured country that
                 the house has a plugin for; the click lands inside the plugin.
                 No logos of services we can't play: a logo you can't follow is
                 a small lie (the owner asked exactly for this, 27-dic) -->
            <div v-if="whereMine.length" class="where-row mt-3">
              <span class="hero-note">{{ t('where.title') }}</span>
              <button v-for="s in whereMine" :key="s.provider_id"
                      class="where-chip" :disabled="whereBusy"
                      :title="`${s.name} · ${t(wherePkgKey(s.pkg))}`"
                      @click="openWhere(s)">
                <img v-if="s.logo" :src="s.logo" :alt="s.name" />
                <span v-else>{{ s.name }}</span>
              </button>
            </div>
            <div v-if="d.genres?.length" class="d-flex flex-wrap ga-1 mt-3">
              <v-chip v-for="g in d.genres" :key="g" size="small" variant="tonal"
                      class="genre-chip" :title="g" @click="goGenre(g)">
                {{ g }}
              </v-chip>
            </div>
            <p v-if="epOverview" class="hero-summary">{{ epOverview }}</p>
            <p v-else-if="d.overview" class="hero-summary">{{ d.overview }}</p>
            <p v-if="status?.key === 'airing' && d.next_ep?.air_date" class="hero-note">
              {{ t('tmdbd.nextEp', { ep: `T${d.next_ep.season} · E${d.next_ep.episode}`,
                                    date: d.next_ep.air_date }) }}
            </p>
          </div>
        </div>
      </div>

      <!-- cast (TMDB credits), like on the own-movie details -->
      <template v-if="d.cast?.length">
        <div class="section-head">{{ t('tmdbd.cast') }}</div>
        <CastRow :cast="d.cast" :hint="d.title" />
      </template>

      <!-- TMDB seasons (expandable with their episodes) -->
      <template v-if="isTv && d.seasons?.length">
        <div class="section-head">{{ t('series.seasons') }}</div>
        <div v-if="libSeasons && d.seasons?.length" class="section-sub mb-2">
          {{ t('series.missingOf', {
               have: d.seasons.filter(x => x.season && libSeasons[x.season] != null).length,
               total: d.seasons.filter(x => x.season > 0).length }) }}
        </div>
        <div v-for="s in d.seasons.filter(x => (x.season || 0) > 0)" :key="s.season">
          <div class="season-row" @click="goSeason(s.season)">
            <div class="season-cover">
              <img v-if="s.poster" :src="s.poster" loading="lazy" :alt="s.title" />
              <div v-else class="poster-fallback"><v-icon size="22">mdi-television-classic</v-icon></div>
            </div>
            <div class="season-main">
              <div class="season-title">
                {{ s.title || t('series.seasonN', { n: s.season }) }}
                <v-chip v-if="libSeasons?.[s.season]" size="x-small" color="success"
                        variant="tonal" class="ms-2">
                  <v-icon start size="12">mdi-check-circle</v-icon>{{ t('series.inLibrary') }}
                </v-chip>
                <v-chip v-else-if="libSeasons" size="x-small" color="error"
                        variant="outlined" class="ms-2">{{ t('series.missingBadge') }}</v-chip>
              </div>
              <div class="season-sub">
                {{ [s.air_date?.slice(0, 4),
                    s.episode_count ? t('series.episodesN', { n: s.episode_count }) : ''
                ].filter(Boolean).join(' · ') }}
                <span v-if="rtS[s.season]?.tomato" class="rt-badge"
                      :title="`Tomatometer${rtS[s.season].avg ? ' · ' + rtS[s.season].avg + '/10' : ''}`">
                  <BrandIcon brand="rt" :size="12" /> {{ rtS[s.season].tomato }}%
                </span>
                <span v-if="rtS[s.season]?.pop" class="rt-badge"
                      title="Popcornmeter">
                  <v-icon size="13" color="#f5c518">mdi-popcorn</v-icon>
                  {{ rtS[s.season].pop }}%
                </span>
              </div>
              <div v-if="s.overview" class="season-overview text-truncate-2">{{ s.overview }}</div>
            </div>
            <!-- the request rides the season row itself (owner, 2-ene, photo
                 of Criminal Minds: «el Request por temporada sigue sin
                 funcionar» — the hero menu was too far away to find): one
                 tap asks Seerr for this season, and the row says so -->
            <v-chip v-if="seasonRequested(s.season)" size="x-small" variant="tonal"
                    color="success" :title="t('tmdbd.alreadyRequested')">
              <v-icon size="12" class="me-1">mdi-check-circle</v-icon>{{ t('tmdbd.requestedNow') }}
            </v-chip>
            <v-btn v-else-if="seerr.configured" size="small" variant="tonal"
                   color="primary" :loading="requesting"
                   :title="t('series.requestSeason')"
                   @click.stop="requestMedia({ seasons: [s.season] })">
              <v-icon size="14" class="me-1">mdi-download</v-icon>{{ t('tmdbd.request') }}
            </v-btn>
            <v-icon size="16">{{ openSeason === s.season ? 'mdi-chevron-up' : 'mdi-chevron-down' }}</v-icon>
          </div>
          <div v-if="openSeason === s.season" class="ep-list">
            <v-progress-linear v-if="!seasonEps[s.season]" indeterminate density="compact" />
            <div v-for="e in seasonEps[s.season]?.episodes || []" :key="e.episode"
                 class="ep-row">
              <div class="ep-still">
                <img v-if="e.still" :src="e.still" loading="lazy" :alt="e.title" />
                <div v-else class="poster-fallback"><v-icon size="18">mdi-image-outline</v-icon></div>
              </div>
              <div class="ep-main">
                <div class="ep-title">
                  <span class="ep-num">E{{ e.episode }}</span> {{ e.title }}
                  <span v-if="e.air_date" class="ep-date">{{ e.air_date }}</span>
                </div>
                <div v-if="e.overview" class="ep-overview">{{ e.overview }}</div>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- collection: the other movies of the saga -->
      <template v-if="!isTv && d.collection?.parts?.length">
        <div class="section-head">{{ d.collection.name }}</div>
        <div class="rec-grid">
          <div v-for="p in d.collection.parts" :key="p.tmdb_id" class="rec-card"
               @click="router.push(`/tmdb/movie/${p.tmdb_id}`)">
            <div class="rec-img"><img :src="p.poster" loading="lazy" :alt="p.title" /></div>
            <div class="rec-title text-truncate">{{ p.title }}</div>
            <div class="rec-year">{{ p.year || '' }}</div>
          </div>
        </div>
      </template>
      <!-- related titles: same as on the own series details -->
      <template v-if="recs.length">
        <div class="section-head">{{ t('tmdbd.related') }}</div>
        <div class="rec-grid">
          <div v-for="r in recs" :key="r.tmdb_id" class="rec-card"
               @click="goRec(r)">
            <div class="rec-img" :class="{ owned: recsIn[`${kind}:${r.tmdb_id}`],
                  where: !!recSvc(r.tmdb_id), ...frameClass(r.tmdb_id) }">
              <img :src="r.poster" loading="lazy" :alt="r.title" />
              <img v-if="recSvc(r.tmdb_id)?.logo" class="rec-svc"
                   :src="recSvc(r.tmdb_id).logo" :alt="recSvc(r.tmdb_id).name"
                   :title="recSvc(r.tmdb_id).name" />
              <div v-if="recsIn[`${kind}:${r.tmdb_id}`]" class="rec-owned">
                <v-icon size="13">{{ halfOwned(r.tmdb_id) ? 'mdi-download' : 'mdi-check-circle' }}</v-icon>
                {{ t(halfOwned(r.tmdb_id) ? 'series.partiallyDownloaded' : 'series.inLibrary') }}
              </div>
            </div>
            <div class="rec-title text-truncate">{{ r.title }}</div>
            <div class="rec-year">{{ r.year || '' }}</div>
          </div>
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
  min-height: 280px;
}
.hero-bg { position: absolute; inset: 0; background-size: cover; background-position: center 20%; }
.hero-fade {
  position: absolute; inset: 0; pointer-events: none;
  background: linear-gradient(180deg, rgba(24, 24, 24, 0.35) 0%,
    rgba(24, 24, 24, 0.82) 70%, #181818 100%);
}
.hero-body { position: relative; display: flex; gap: 26px; align-items: flex-end; padding: 28px; }
/* airing band (detail of a program from the guide): compact and clear of
   the back arrow */
.air-bar {
  position: relative; z-index: 2;
  display: flex; align-items: center; gap: 14px;
  padding: 16px 28px 0 64px;
}
.air-when {
  display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap;
  font-size: 13px; color: #c9c9c9; min-width: 0;
}
.air-ch-name { color: #fff; font-size: 14px; }
.air-te { color: #90caf9; font-weight: 600; }
.air-live {
  color: #ff8a80; font-size: 11px;
  text-transform: uppercase; letter-spacing: 0.4px;
}
.air-soon {
  display: inline-flex; align-items: center;
  font-size: 12.5px; color: #90caf9; cursor: default;
  background: rgba(0, 0, 0, 0.4); border-radius: 8px; padding: 5px 12px;
}
.hero-ep { margin-top: 6px; font-size: 14.5px; color: #e8e8e8; }
.hero-poster {
  flex: none; width: 170px; aspect-ratio: 2 / 3;
  border-radius: 10px; overflow: hidden; background: rgb(var(--v-theme-background));
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
}
.hero-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center; color: #4d4d4d;
}
.hero-info { min-width: 0; padding-bottom: 4px; }
.hero-title { font-size: 2rem; font-weight: 700; line-height: 1.15; }
.status-chip { vertical-align: 6px; margin-left: 10px; font-weight: 600; }
.hero-meta { margin-top: 6px; font-size: 13px; color: #c9c9c9; }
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
/* mobile portrait: no vote counts (the chips stop stacking one per line)
   and the action icons travel together (owner, 2-ene) */
@media (max-width: 700px) {
  .rating-sub { display: none; }
  .hero-actions { gap: 2px; }
  .hero-actions :deep(.v-btn.icon) { margin-inline: -5px; }
}
.hero-actions { display: flex; align-items: center; gap: 10px; margin-top: 16px;
  /* the row wraps: with trailer + theme + note + Request the button used to
     hang off the right edge on a phone (owner's photo, 2-ene) */
  flex-wrap: wrap; }
/* the hero's round buttons (reel + music note): the same circle the other
   fichas wear (DetailShell) — this card follows the unified treatment */
.trailer-play { flex: none; width: 46px; height: 46px; border-radius: 50%;
  display: inline-flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.45); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.35); transition: background 0.15s; }
.trailer-play:hover { background: rgba(3, 169, 244, 0.85); }
.hero-note { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
/* «Otras formas de ver»: the service logos, small squares on a soft chip;
   the click jumps into the plugin (the core resolves the title there) */
.where-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.where-chip {
  display: inline-flex; align-items: center; height: 26px; padding: 0 6px;
  border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 6px;
  background: rgba(0, 0, 0, 0.35); color: #fff; cursor: pointer; font-size: 12px;
}
.where-chip:disabled { opacity: 0.6; cursor: default; }
.where-chip img { height: 20px; width: 20px; object-fit: contain; border-radius: 4px; }
.back-btn {
  position: absolute; top: 14px; left: 14px; z-index: 3;
  width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18);
  transition: background 0.15s;
}
.back-btn:hover { background: rgba(0, 0, 0, 0.8); }
.genre-chip { cursor: pointer; }
.genre-chip:hover { background: rgba(3, 169, 244, 0.3); color: #fff; }
.rt-badge {
  display: inline-flex; align-items: center; gap: 3px; margin-left: 8px;
  font-size: 12px; font-weight: 600; color: #e8e8e8;
  background: rgba(0, 0, 0, 0.35); border-radius: 6px; padding: 1px 6px;
}
.rec-img.owned { outline: 2px solid #4caf50; outline-offset: -2px; }
/* the cyan frame + service chip: on a service you have, and the click opens
   that plugin's ficha directly (the recroute marks). The chip must outrank
   `.rec-img img` (the poster filler) or the logo paints as a second poster */
.rec-img.where { outline: 2px solid #00bcd4; outline-offset: -2px; }
.rec-img img.rec-svc {
  position: absolute; top: 6px; right: 6px; z-index: 2;
  width: 26px; height: 26px; border-radius: 6px; padding: 3px;
  object-fit: contain; background: rgba(0, 0, 0, 0.62);
}
.rec-owned {
  position: absolute; left: 0; right: 0; bottom: 0; z-index: 2;
  display: flex; align-items: center; gap: 4px;
  padding: 3px 6px; font-size: 11px; font-weight: 600; color: #fff;
  background: rgba(46, 125, 50, 0.92);
}
.hero-summary { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9; max-width: 760px; }

.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 10px; }
.season-row { display: flex; align-items: center; gap: 14px; padding: 8px; border-radius: 8px; cursor: pointer; }
.season-row:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.season-cover { width: 56px; height: 84px; flex: none; border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface)); }
.season-cover img { width: 100%; height: 100%; object-fit: cover; display: block; }
.season-main { flex: 1; min-width: 0; }
.season-title { font-size: 14.5px; }
.season-sub { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.season-overview { font-size: 12px; color: #8f8f8f; margin-top: 2px; }
.text-truncate-2 {
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.ep-list { padding: 0 8px 10px 78px; }
.ep-row { display: flex; gap: 12px; padding: 8px 0; border-bottom: 1px solid #262626; }
.ep-row:last-child { border-bottom: none; }
.ep-still { width: 92px; aspect-ratio: 16 / 9; flex: none; border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface)); }
.ep-still img { width: 100%; height: 100%; object-fit: cover; display: block; }
.ep-main { min-width: 0; }
.ep-title { font-size: 13.5px; }
.ep-num { color: #03a9f4; font-weight: 600; margin-right: 4px; }
.ep-date { color: #8f8f8f; font-size: 11.5px; margin-left: 8px; }
.ep-overview { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); margin-top: 2px; }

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
.rec-card:hover .rec-img { transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5); }
/* ownership frames: purple = you have it halfway (seasons missing),
   red = the series ended or was canceled: it won't grow any more */
.rec-img.ongoing { outline-color: #2196f3; }
.rec-img.partial { outline-color: #7c4dff; }
.rec-img.canceled { outline-color: #ff9800; }
.rec-img.dead-partial { outline-color: #ef5350; }
.rec-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.rec-title { margin-top: 8px; font-size: 13.5px; }
.rec-year { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }

@media (max-width: 700px) {
  .hero-body { flex-direction: column; align-items: flex-start; gap: 16px; padding: 20px; }
  .hero-poster { width: 130px; }
  .ep-list { padding-left: 8px; }
  .air-bar { padding: 14px 20px 0 60px; flex-wrap: wrap; }
}
</style>
