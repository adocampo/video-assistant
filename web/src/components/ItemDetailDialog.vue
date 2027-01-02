<script setup>
import { ref, computed, watch, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import { crumbs } from '../lib/toolbar'
import { refreshPlayers, playOn } from '../lib/players'
import { gsettings, loadSettings } from '../lib/settings'
import { langName } from '../lib/langs'
import { plexKey, fileKey, watchOf, resumeAt, seenFor, progressPct, markSeen, markUnseen, fmtResume, playPrefs, loadPrefs, prefsReady, savePrefs, loadWatch } from '../lib/watch'
import { startTask, updateTask, endTask, isCancelled, cancelTask, taskOf, sharedRun } from '../lib/tasks'
import { libProviders } from '../lib/providers'
import { whereMine, whereFor, whereOpen, wherePkgKey, whereDistinct } from '../lib/where'
import { recOpen, recMarks } from '../lib/recroute'
import ProviderBadge from './ProviderBadge.vue'
import PlayButton from './PlayButton.vue'
import BrandIcon from './BrandIcon.vue'
import CastRow from './CastRow.vue'
import MediaDetails from './MediaDetails.vue'
import DetailShell from './DetailShell.vue'

const props = defineProps({
  open: Boolean,
  target: Object, // { libId, ratingKey }
  page: Boolean,  // page mode: the same detail, full-screen (route /movie/…)
})
const emit = defineEmits(['update:open'])

const { t, locale } = useI18n()
const router = useRouter()
const stack = ref([]) // frames: item | show+seasons | season+episodes
const loading = ref(false)
const broken = ref(new Set())

// --- playback (F2) ---
const audioLang = ref('')
// multi-copies/parts of local files: '' = the first one (representative)
const partPath = ref('')

// --- manual metadata reassignment (Plex's "fix match") ----------------------
const fixOpen = ref(false)
const fixQ = ref('')
const fixBusy = ref(false)
const fixResults = ref([])
const canFix = computed(() => frame().type === 'item' && !!head()._fs
                           && head().kind === 'movie')
async function doFixSearch() {
  if (!fixQ.value.trim()) return
  fixBusy.value = true
  try {
    const d = await api.get('/api/tmdb/search',
                            { q: fixQ.value.trim(), lang: locale.value })
    fixResults.value = d.results || []
  } catch {
    fixResults.value = []
  } finally {
    fixBusy.value = false
  }
}
async function applyFix(r) {
  const it = head()
  const libId = frame().libId
  try {
    await api.post(`/api/libraries/${libId}/item/${it.ratingKey}/match`,
                   r ? { tmdb_id: r.tmdb_id, kind: r.kind, lang: locale.value }
                     : { clear: true })
    fixOpen.value = false
    fixResults.value = []
    stack.value = [await frameForItem(libId, it.ratingKey)]  // relax the detail
    window.dispatchEvent(new CustomEvent('vass:matched'))       // and the grid
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t(r ? 'detail.fixDone' : 'detail.fixCleared') }))
  } catch (e) {
    playMsg.value = e.message || String(e)
  }
}
const subLang = ref('')
const playMsg = ref('')
const playing = ref(false)
const audioLangs = () => [...new Set(audios().map((a) => a.languageTag).filter(Boolean))]
// Dispatcharr VOD: audio is chosen by TRACK (X-Tream copies almost never
// carry a language); the value travels as a stream id, same as subs
const audioItems = () => {
  if (head()._darr)
    return audios().length > 1
      ? audios().map((a, i) => ({
          title: `${a.languageTag ? langName(a.languageTag) : t('play.audioN', { n: i + 1 })}`
                 + ` · ${(a.codec || '').toUpperCase()}`,
          value: String(a.index) }))
      : []
  return audioLangs().map((l) => ({ title: langName(l), value: l }))
}

const subPrep = ref(-1)   // -1 idle; 0..100 extracting subtitles
let cancelPrep = false

// progress shown: this dialog instance's one or, if the preparation is being
// run by a previous detail (the user switched sections and came back), the
// live global task's one — the bar and the cancel button reappear
const subsTid = computed(() => {
  try { return `subs:${head().ratingKey}` } catch { return '' }
})
const prepPct = computed(() => {
  const tk = taskOf(subsTid.value)
  if (tk) return tk.pct ?? 0
  return subPrep.value
})
function cancelSubPrep() {
  cancelPrep = true
  cancelTask(subsTid.value)
}

// subtitle tracks already extracted to the cache (preheat or playback): the
// detail shows them as "ready" and the selector marks the available ones;
// "partial" = cached but with few cues (credits/forced): no service
const cachedSubs = ref(new Set())
const partialSubs = ref(new Set())

async function loadCachedSubs(libId, ratingKey, darr = null) {
  cachedSubs.value = new Set()
  partialSubs.value = new Set()
  try {
    // on Dispatcharr VOD the subs cache lives by uuid, not by Plex library
    const url = darr
      ? `/api/darrvod/${darr.src}/subs/${darr.ctype}/${darr.uuid}`
      : `/api/subs/cached/${libId}/${ratingKey}`
    const r = await api.get(url)
    cachedSubs.value = new Set(r.cached)
    partialSubs.value = new Set(r.partial || [])
  } catch { /* if it fails, no indicator */ }
}

// cache management: reprocess from scratch (useful when a text extraction
// came out partial or bad; PGS no longer go through the cache)
const subsBusy = ref(false)
async function reprocessSubs() {
  subsBusy.value = true
  try {
    await api.delete(`/api/subs/cache/${frame().libId}/${head().ratingKey}`)
    await loadCachedSubs(frame().libId, head().ratingKey)
    if (subLang.value) await prepareSubs()   // the progress bar shows it
    await loadCachedSubs(frame().libId, head().ratingKey)
  } catch { /* what to do */ } finally { subsBusy.value = false }
}

// Leaves the subs cached before playing: extraction is a full read of the
// file (≈1-3 min), so we show progress and wait.
// true = ready (or there was nothing to do); false = cancelled or failed.
let prepPartial = false
async function prepareSubs() {
  prepPartial = false
  const tid = `subs:${head().ratingKey}`
  return sharedRun(tid, async () => {
    const pr = await api.post('/api/subs/prepare', {
      lib_id: frame().libId, rating_key: head().ratingKey, subs: subLang.value,
    })
    if (pr.ready) {
      prepPartial = !!pr.partial
      return true
    }
    subPrep.value = 0
    cancelPrep = false
    // the global bar shows the progress even if the detail is closed: the loop
    // stays here (alive in this closure) and the video is sent only when ready
    startTask(tid, t('play.subsPreparingOf', { title: head().title, pct: 0 }))
    try {
      for (;;) {
        await new Promise((r) => setTimeout(r, 2000))
        if (cancelPrep || isCancelled(tid)) return false
        let s
        try {
          s = await api.get(`/api/subs/status/${pr.job}`)
        } catch { return true }   // if VASS restarted, move on without waiting more
        subPrep.value = s.pct || 0
        updateTask(tid, { label: t('play.subsPreparingOf', { title: head().title, pct: s.pct || 0 }) })
        if (s.state === 'ready') {
          // is the track we just extracted actually a credits SRT?
          await loadCachedSubs(frame().libId, head().ratingKey)
          if (partialSubs.value.has(String(subLang.value))) prepPartial = true
          return true
        }
        if (s.state === 'error') return false
      }
    } finally { endTask(tid) }
  })
}

// --- subs of a Dispatcharr VOD: the track has to be demuxed from the remote
// MKV (several minutes the first time, cached forever after); same progress
// dance as prepareSubs ===
const darrSubPos = () => subs().findIndex((x) => String(x.id) === String(subLang.value))
const darrVttUrl = (pos) => {
  const it = head()
  return `/api/darrvod/${it._darr.src}/subs/${it._darr.ctype}/${it._darr.uuid}/${pos}/vtt`
}
async function prepareDarrSubs() {
  const it = head()
  const pos = darrSubPos()
  if (pos < 0) return false
  const tid = `subs:${it.ratingKey}`
  return sharedRun(tid, async () => {
    const dur = Math.round((it.duration || 0) / 1000)
    const r = await api.post(`/api/darrvod/${it._darr.src}/subs/${it._darr.ctype}`
      + `/${it._darr.uuid}/${pos}?dur=${dur}`)
    if (r.state === 'ready') return true
    subPrep.value = 0
    cancelPrep = false
    startTask(tid, t('play.subsPreparingOf', { title: it.title, pct: 0 }))
    try {
      for (;;) {
        await new Promise((res) => setTimeout(res, 2000))
        if (cancelPrep || isCancelled(tid)) return false
        let s
        try {
          s = await api.get(`/api/darrvod/subs/status/${encodeURIComponent(r.job)}`)
        } catch { return true }   // VASS restarted: move on, the relay re-extracts if needed
        subPrep.value = s.pct || 0
        updateTask(tid, { label: t('play.subsPreparingOf', { title: it.title, pct: s.pct || 0 }) })
        if (s.state === 'ready') {
          // the track's ✓ appears without reopening the detail
          const id = String(subs()[pos]?.id)
          if (id) cachedSubs.value = new Set([...cachedSubs.value, id])
          return true
        }
        if (s.state === 'error') return false
      }
    } finally { endTask(tid) }
  })
}

// with a group on the bar, the main button plays straight to the primary
// (+N): that logic now lives in PlayButton, shared with the full-screen detail

// --- watching: resume and mark ----------------------------------------------
function playTarget() {
  const it = head()
  if (it._darr)
    return { kind: 'darrvod', src_id: it._darr.src, ctype: it._darr.ctype,
             uuid: it._darr.uuid, title: it.title,
             lib_id: frame().libId, rating_key: it.ratingKey, // the expanded bar asks for the detail through here
             dur: Math.round((it.duration || 0) / 1000) }
  return it._fs
    ? { kind: 'file', src_id: it._fs.src, path: partPath.value || it._fs.path }
    : { kind: 'plex', lib_id: frame().libId, rating_key: it.ratingKey }
}
const watchKey = computed(() => {
  const it = head()
  if (!it) return ''
  return it._fs ? fileKey(it._fs.src, partPath.value || it._fs.path)
                : plexKey(frame().libId, it.ratingKey)
})
const watchKind = computed(() => (head()?.parentIndex ? 'episode' : 'movie'))
// our state wins; if we don't have it, what Plex already knows (local files,
// of course, only know what is watched through here)
const seen = computed(() => {
  const it = head()
  if (!it) return false
  return seenFor(watchKey.value, it._fs ? false : !!it.viewCount)
})
const watchPct = computed(() => (seen.value ? 0 : progressPct(watchKey.value)))
const resumeAsk = ref(null)   // { at, player } while we ask

async function toggleSeen() {
  const it = head()
  if (seen.value) {
    await markUnseen(watchKey.value)
    // if the season or the series were marked whole by VASS, they aren't anymore
    const lib = frame()?.libId
    for (const pk of [it.parentRatingKey, it.grandparentRatingKey]) {
      if (!pk || !lib) continue
      const mk = plexKey(lib, pk)
      if (watchOf(mk)?.completed) await markUnseen(mk)
    }
  } else await markSeen({ itemKey: watchKey.value, kind: watchKind.value,
                          title: it.title,
                          duration: Math.round((it.duration || 0) / 1000) })
}

async function playOnPlayer(p, start = null) {
  if (start === null) {
    // if there is a saved point (ours, or the one Plex has for the item),
    // we ask: continue or start from scratch
    const at = resumeAt(watchKey.value, (head().viewOffset || 0) / 1000)
    if (at) { resumeAsk.value = { at, player: p }; return }
    start = 0
  }
  const resume = start
  resumeAsk.value = null
  playing.value = true
  playMsg.value = ''
  savePrefs(watchKey.value, audioLang.value, subLang.value)
  try {
    let subsWarn = false
    const it = head()
    let subsVtt = ''
    if (subLang.value && it._darr) {
      // Dispatcharr VOD: the track is extracted from the remote MKV (the first
      // time it takes a while: the whole movie has to be demuxed); once ready,
      // in the browser it travels on the side as a <track> and on external
      // devices the relay burns it in
      if (await prepareDarrSubs()) {
        const pos = darrSubPos()
        if (pos >= 0 && p.kind === 'browser') subsVtt = darrVttUrl(pos)
      } else subsWarn = true
    } else if (subLang.value && !(await prepareSubs())) subsWarn = true
    // metadata for the bar: title, subtitle line, poster and fanart
    const meta = {
      title: it.title,
      subtitle: it.grandparentTitle
        ? `${it.grandparentTitle} · ${t('detail.season')} ${it.parentIndex} · E${it.index}`
        : [it.year, (it.genre || []).slice(0, 2).join(', ')].filter(Boolean).join(' · '),
      thumb: imgUrl(frame().libId, it.thumb),
      art: imgUrl(frame().libId, it.art),
      watchKind: watchKind.value,
      subsVtt,
    }
    const r = await playOn(p.id, playTarget(),
      audioLang.value, subLang.value, meta, resume)
    // like on MA: on play the dialog closes and the bar stays
    emit('update:open', false)
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: subsWarn
        ? t('play.subsFailed')
        : prepPartial
          ? t('play.subsPartial')
          : t('play.started', { title: r.title, player: r.player }),
    }))
  } catch (e) {
    playMsg.value = e.message || String(e)
    // the detail may no longer be open (the user switched sections while the
    // subs were being prepared): the failure has to be shown anyway
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: t('play.sendFailed', { error: e.message || String(e) }),
    }))
  } finally {
    playing.value = false
    subPrep.value = -1
  }
}

async function frameForItem(libId, ratingKey) {
  const d = await api.get(`/api/libraries/${libId}/item/${ratingKey}`,
                          { lang: locale.value })
  if (d.kind === 'show' && !d.leaf) {
    const seasons = await api.get(`/api/libraries/${libId}/children/${ratingKey}`,
                                  { lang: locale.value })
    return { type: 'show', libId, item: d, seasons }
  }
  loadCachedSubs(libId, ratingKey, d._darr || null)
  return { type: 'item', libId, item: d }
}

async function openTarget() {
  if (!props.target) return
  loading.value = true
  stack.value = []
  playMsg.value = ''
  audioLang.value = ''
  subLang.value = ''
  partPath.value = ''
  subPrep.value = -1
  loadWatch()      // resume asks for the fresh point, not the one from when the page loaded
  loadSettings()   // the PGS toggle may have changed from another screen
  refreshPlayers()
  try {
    stack.value = [await frameForItem(props.target.libId, props.target.ratingKey)]
    // if it is split, start with the first part
    partPath.value = stack.value[0]?.item?._fs?.parts?.[0]?.path || ''
    if (props.page) {   // the full-screen detail also offers favorite
      api.get('/api/favorites').then((f) => { favorites.value = f }).catch(() => {})
      api.get('/api/libraries').then((ls) => {
        libInfo.value = ls.find((x) => x.id === props.target.libId) || null
      }).catch(() => {})
    }
    // tracks from last time: audio language and subtitle preloaded
    if (!prefsReady()) await loadPrefs()
    const pr = playPrefs.value[watchKey.value]
    if (pr) {
      if (pr.audio && audioItems().some((x) => x.value === pr.audio)) audioLang.value = pr.audio
      if (pr.sub && subTracks().some((x) => String(x.value) === String(pr.sub)))
        subLang.value = pr.sub
    }
  } catch {
    stack.value = []
  } finally {
    loading.value = false
  }
}
// immediate: in page mode (direct route) the component is born already open
// and nobody touches the props again; in dialog mode target starts null and
// it does nothing until the first click
watch(() => [props.open, props.target], openTarget, { immediate: true })

function close() { emit('update:open', false) }
function back() { stack.value.pop() }

async function openSeason(season) {
  loading.value = true
  try {
    const episodes = await api.get(
      `/api/libraries/${stack.value[0].libId}/children/${season.ratingKey}`,
      { lang: locale.value })
    stack.value.push({ type: 'season', libId: stack.value[0].libId,
                       show: stack.value[0].item, season, episodes })
  } finally {
    loading.value = false
  }
}
async function openEpisode(ep) {
  loading.value = true
  try {
    stack.value.push(await frameForItem(stack.value[0].libId, ep.ratingKey))
  } finally {
    loading.value = false
  }
}

const frame = () => stack.value[stack.value.length - 1]
const head = () => {
  const f = frame()
  if (!f) return {}
  return f.type === 'season' ? f.season : f.item
}
// cast: `cast` is the Plex shape (with photo); `Roles` the one from files
// without a fresh match — the detail paints them the same, no photo if none
const castList = computed(() => {
  const h = head()
  return h.cast?.length ? h.cast : h.Roles || []
})
// origin badge of the detail: the item's library (the SPA's shared map)
const prov = computed(() => libProviders().value[frame()?.libId] || 'other')

// page mode on an episode: breadcrumb Series → show → season, navigable
// (the /movie/… route doesn't say which show it comes from: the episode itself does)
const epCrumbs = computed(() => {
  const it = head()
  if (!props.page || it.kind !== 'episode' || !it.grandparentRatingKey) return []
  const lib = frame().libId
  return [
    { title: t('nav.shows'), to: '/series' },
    { title: it.grandparentTitle || '', to: `/series/${lib}/${it.grandparentRatingKey}` },
    { title: it.parentTitle || t('series.seasonN', { n: it.parentIndex }),
      to: `/series/${lib}/${it.grandparentRatingKey}/season/${it.parentRatingKey}` },
  ]
})
if (props.page) {
  let myCrumbs = []
  watch(epCrumbs, (v) => { myCrumbs = v; crumbs.value = v }, { immediate: true })
  // (title and icon are already decided by the shell: the /movie/… route
  // carries libId and the toolbar shows the category from the first frame)
  onUnmounted(() => { if (crumbs.value === myCrumbs) crumbs.value = [] })
}
const parts0 = () => {
  const it = frame()?.type === 'item' ? frame().item : null
  return (it?.media || []).flatMap((m) => m.parts || [])
}
const audios = () => parts0().flatMap((p) => p.audio_streams || [])
const subs = () => parts0().flatMap((p) => p.subtitle_streams || [])
// files split into several parts (pt1/pt2, CD1/CD2…): the detail lets you
// choose which one to play; the grid always opens with the first
const parts = () => (frame().type === 'item' ? (head()._fs?.parts || []) : [])
// usable subtitle tracks: text ones always; image ones (PGS) only if the
// global setting is on — they are burned via pgssub→libass, costlier. If
// there are several in the same language they are listed apart and the exact
// track is asked for by Plex id, because the first is not always the complete one
const TEXT_SUBS = new Set(['subrip', 'ass', 'ssa', 'srt', 'webvtt', 'mov_text'])
const PGS_SUBS = new Set(['hdmv_pgs_subtitle', 'pgs'])
const isPgs = (s) => PGS_SUBS.has(s?.codec)
const subUsable = (s) => TEXT_SUBS.has(s.codec)
  || (gsettings.value.pgsSubs && PGS_SUBS.has(s.codec))
const selIsPgs = () => isPgs(subs().find((x) => String(x.id) === String(subLang.value)))
// many rips don't set the forced flag in the container and leave it only in
// the track title ("Spanish Forced", "Forzados"...): it still works
const subForced = (s) => s.forced || /forc|forz/i.test(s.title || '')
const subTracks = () => {
  // tracks without language (typical in X-Tream copies) also count: without
  // them the list would show tracks the selector doesn't offer
  const list = subs().filter((s) => subUsable(s))
  const perLang = {}
  for (const s of list) perLang[s.languageTag || ''] = (perLang[s.languageTag || ''] || 0) + 1
  const seen = {}
  return list.map((s) => {
    const tag = s.languageTag || ''
    let label = tag ? langName(tag) : t('play.subUnknown')
    if (perLang[tag] > 1) {
      seen[tag] = (seen[tag] || 0) + 1
      label += ` ${seen[tag]}`
    }
    if (subForced(s)) label += ` ${t('play.subForced')}`
    if (isPgs(s)) label += ` ${t('play.subPgs')}`
    if (cachedSubs.value.has(String(s.id))) label += ' ✓'
    else if (partialSubs.value.has(String(s.id))) label += ' ⚠'
    return { title: label, value: String(s.id) }
  })
}

// genres lead to the filtered catalog (movies or series depending on type)
function goGenre(g) {
  const base = head().kind === 'movie' ? '/movies' : '/series'
  emit('update:open', false)
  router.push({ path: base, query: { genre: g } })
}

// --- related titles: in page mode, movies have theirs too -----
const recs = ref([])
const recsIn = ref({})
const recsWhere = ref({})    // "movie:id" → streams on one of my services
const recGrid = computed(() => recs.value.map((r) => {
  const own = recsIn.value[`movie:${r.tmdb_id}`]
  return { ...r, owned: !!own,
           ...recMarks(own, recsWhere.value[`movie:${r.tmdb_id}`]) }
}))
// owned → its library ficha; on your service → the plugin's ficha; else TMDB
async function openRec(r) {
  const own = recsIn.value[`movie:${r.tmdb_id}`]
  if (await recOpen({ kind: 'movie', tmdb_id: r.tmdb_id, title: r.title, year: r.year },
                    own, recsWhere.value[`movie:${r.tmdb_id}`], router))
    return
  router.push(`/tmdb/movie/${r.tmdb_id}`)
}
const movieTmdbId = computed(() => {
  const g = (head()?.guids || []).find((x) => x.startsWith('tmdb://'))
  return g ? Number(g.slice(7)) : null
})
// --- «Otras formas de ver» on the local ficha: the same band the plugin's
// wears, minus the library chip (we're already inside the library). A logo
// jumps with one click into the plugin that fronts that service (Esa cosa
// con alas, 29-dic: the VOD copy stayed blind to its Movistar twin).
const where = ref([])
const whereBusy = ref(false)
const whereOthers = computed(() => whereDistinct(where.value))
watch(() => props.open && movieTmdbId.value, async (id) => {
  where.value = []
  if (!id) return
  const svcs = await whereFor('movie', id)
  if (props.open && movieTmdbId.value === id) where.value = svcs
}, { immediate: true })
async function openWhere(s) {
  const it = head()
  if (!movieTmdbId.value || !it) return
  whereBusy.value = true
  try {
    const r = await whereOpen('movie', movieTmdbId.value, s.provider_id,
                              it.title, it.year)
    const f = r?.found
    if (f) {
      const q = { ref: f.ref, title: f.title }
      if (f.poster) q.poster = f.poster
      router.push({ path: `/plugin-ficha/${f.plugin_id}/${f.provider}`, query: q })
      return
    }
    window.dispatchEvent(new CustomEvent('vass:toast', { detail: t('where.gone', {
      title: it.title || '', service: s.name || s.provider_id,
    }) }))
  } finally { whereBusy.value = false }
}
// --- trailer in the hero (page mode): a Plex movie carries its own TMDB id,
// so the trailer comes from the same endpoint the TMDB card uses. TMDB has
// none → no button on the hero, never a ghost one.
// The theme song rides with it (mode "theme"): the core's guarded iTunes
// probe, {} when nothing trustworthy matches. Its own gen: a slow iTunes
// must never hold the trailer's answer hostage.
const trailer = ref(null)
const themeSong = ref(null)
const themePending = ref(false)
let trailerGen = 0
let themeGen = 0
const trailerTmdb = computed(() => {
  if (!props.open) return null
  if (head()?.kind !== 'movie' || !movieTmdbId.value) return null
  return movieTmdbId.value
})
watch(trailerTmdb, async (id) => {
  const gen = ++trailerGen
  trailer.value = null
  if (!id) return
  const r = await api.get(`/api/tmdb/movie/${id}/trailer`,
                          { lang: locale.value }).catch(() => null)
  if (gen !== trailerGen) return
  trailer.value = r?.yt ? { key: r.yt, name: r.name || '' } : null
}, { immediate: true })
watch(trailerTmdb, async (id) => {
  const gen = ++themeGen
  themeSong.value = null
  themePending.value = !!id
  if (!id) return
  const r = await api.get(`/api/tmdb/movie/${id}/theme`).catch(() => null)
  if (gen !== themeGen) return
  themeSong.value = r?.url ? { url: r.url, title: r.title || '', artist: r.artist || '' } : null
  themePending.value = false
}, { immediate: true })
watch(() => [props.open && props.page, movieTmdbId.value], async ([on, id]) => {
  recs.value = []
  recsIn.value = {}
  recsWhere.value = {}
  if (!on || !id) return
  try {
    const r = await api.get(`/api/tmdb/movie/${id}/recommendations`,
                            { lang: locale.value })
    recs.value = r || []
    if (recs.value.length)   // which ones you already own (green band)
      api.get('/api/inlibrary',
              { movie: recs.value.map((x) => x.tmdb_id).join(',') })
        .then((m) => { recsIn.value = m || {} }).catch(() => {})
    whereMine(recs.value.map((x) => ({ kind: 'movie', tmdb_id: x.tmdb_id })))
      .then((w) => { recsWhere.value = w }).catch(() => {})
  } catch { /* TMDB down: detail without related titles */ }
}, { immediate: true })

// --- full-screen detail: the same the series detail shows ---------------
// favorite, external ratings, backup fanart and "where each piece of data
// comes from"; all of it in the same row order so the two sister details
// look the same
const favorites = ref([])
const favKey = computed(() => {
  const f = frame()
  const it = head()
  return f && it ? `plex:${f.libId}:${it.ratingKey}` : ''
})
const isFav = computed(() => favorites.value.some((x) => x.item_key === favKey.value))
async function toggleFav() {
  const it = head()
  if (!it || !favKey.value) return
  try {
    if (isFav.value)
      await api.delete(`/api/favorites?item_key=${encodeURIComponent(favKey.value)}`)
    else
      await api.post('/api/favorites', { item_key: favKey.value,
        kind: it.kind === 'episode' ? 'episode' : 'movie',
        title: it.title, year: it.year, thumb: it.thumb })
    favorites.value = await api.get('/api/favorites').catch(() => favorites.value)
  } catch { /* what to do */ }
}
// the two icons of the series detail: mark and unmark, each one its own
async function setSeen(w) { if (w !== seen.value) await toggleSeen() }

const tmdb = ref(null)
const ratings = ref({})
const libInfo = ref(null)
const heroBg = computed(() => {
  const f = frame()
  const it = head()
  if (f && it?.art) return imgUrl(f.libId, it.art)
  return tmdb.value?.backdrop || ''
})
const metaLine = computed(() => {
  const it = head()
  const bits = []
  if (it.parentIndex && frame()?.type === 'item')
    bits.push(`${t('detail.season')} ${it.parentIndex} · E${it.index}`)
  else if (it.year) bits.push(it.year)
  if (it.duration) bits.push(fmtDuration(it.duration))
  if (it.contentRating) bits.push(it.contentRating)
  return bits.filter(Boolean).join(' · ')
})
const ratingChips = computed(() => {
  const out = []
  const id = tmdb.value?.imdb_id
  if (tmdb.value?.rating)
    out.push({ brand: 'tmdb', label: 'TMDB',
               href: `https://www.themoviedb.org/movie/${movieTmdbId.value}`,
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
const providerRows = computed(() => {
  const rows = []
  const l = libInfo.value
  const it = head()
  if (l && l.source_kind === 'plex' && it?.ratingKey)
    rows.push({ icon: 'mdi-plex',
      title: `Plex Media Server Library (${l.server || l.title})`,
      badge: t('series.libraryBadge'),
      uri: `plex://${l.machine_id || '?'}/library/metadata/${it.ratingKey}` })
  rows.push({ icon: 'mdi-database', title: t('series.vassLibrary'),
              uri: `library://movies/${it?.ratingKey || ''}` })
  if (movieTmdbId.value)
    rows.push({ icon: 'mdi-tmdb', title: 'TMDB',
                uri: `https://www.themoviedb.org/movie/${movieTmdbId.value}`,
                link: true })
  return rows
})
// Seerr on the darr ficha: the same door the TMDB detail has — the chip
// walks to the title's Seerr page, and while no request stands, the heart
// asks for it (owner, 2-ene: «en las cosas de dispatcharr no sale lo de
// seerr, me puede llegar a interesar»). Declared before the watch below:
// it fires immediately and touches these.
const seerr = ref({ configured: false })
const requesting = ref(false)
// an episode ficha borrows its show's TMDB guid on darr, but a Plex episode
// carries its OWN episode guid: Seerr speaks in series ids, so when the card
// knows its grandparent the show is asked for its id. And Seerr must hear
// «tv» with the season the episode belongs to — never the movie the guid
// would suggest, never the whole series
const isEpisode = computed(() => !!head()?.parentIndex)
const seerrSeason = computed(() => head()?.parentIndex || 0)
const seerrTmdbId = ref(null)
function seasonRequested() {
  const s = seerr.value
  return !!s.requested && (!!s.whole || !!(s.seasons || {})[seerrSeason.value])
}
const seerrHref = computed(() => {
  const base = (gsettings.value.seerrUrl || '').replace(/\/+$/, '')
  if (!base || !seerr.value.configured || !seerrTmdbId.value) return ''
  return `${base}/${isEpisode.value ? 'tv' : 'movie'}/${seerrTmdbId.value}`
})
const epNumber = computed(() => head()?.index || 0)
async function requestMedia(extras = {}) {
  requesting.value = true
  try {
    const payload = isEpisode.value
      ? { kind: 'tv', tmdb_id: seerrTmdbId.value, ...extras }
      : { kind: 'movie', tmdb_id: seerrTmdbId.value }
    await api.post('/api/seerr/request', payload)
    seerr.value = await api.get('/api/seerr/status',
      { kind: isEpisode.value ? 'tv' : 'movie', tmdb_id: seerrTmdbId.value })
      .catch(() => ({ ...seerr.value, requested: true }))
    window.dispatchEvent(new CustomEvent('vass:toast', { detail: t('tmdbd.requestedNow') }))
  } catch (err) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t('tmdbd.requestFailed', { error: err.message || err }) }))
  } finally { requesting.value = false }
}
// the status rides both modes: the page and the popup (the episode dialog
// is exactly where the per-season request earns its keep, and the popup
// never ran the page-mode furniture)
watch(() => [props.open, movieTmdbId.value], async ([on, id]) => {
  seerr.value = { configured: false }
  seerrTmdbId.value = null
  if (!on || !id) return
  let tid = id
  const it = head()
  if (it?.parentIndex && it?.grandparentRatingKey) {
    const f = frame()
    const d = await api.get(`/api/libraries/${f?.libId}/item/${it.grandparentRatingKey}`, {})
      .catch(() => null)
    const g = (d?.guids || []).find((x) => x.startsWith('tmdb://'))
    if (g) tid = Number(g.slice(7))
  }
  seerrTmdbId.value = tid
  seerr.value = await api.get('/api/seerr/status',
    { kind: isEpisode.value ? 'tv' : 'movie', tmdb_id: tid })
    .catch(() => ({ configured: false }))
}, { immediate: true })
watch(() => [props.open && props.page, movieTmdbId.value], async ([on, id]) => {
  tmdb.value = null
  ratings.value = {}
  if (!on || !id) return
  const lang = locale.value
  tmdb.value = await api.get(`/api/tmdb/movie/${id}`, { lang }).catch(() => null)
  ratings.value = await api.get(`/api/tmdb/ratings/movie/${id}`, { lang })
    .catch(() => ({}))
}, { immediate: true })

// --- what the shell asks for, already normalized ---
const posterSrc = computed(() => {
  const f = frame()
  const it = head()
  return f && it?.thumb ? imgUrl(f.libId, it.thumb) : ''
})
const titleChips = computed(() => {
  const out = []
  if (seen.value)
    out.push({ icon: 'mdi-check-circle', color: 'success', label: t('watch.watched') })
  else if (watchPct.value)
    out.push({ icon: 'mdi-bookmark', color: 'primary',
               label: t('watch.inProgress', { pct: watchPct.value }) })
  return out
})
</script>

<template>
  <!-- The presentation lives in DetailShell (one template for all details);
       what stays here is the Plex logic: stack, watching, subtitles and
       fix-match, which enter through the shell's slots -->
  <DetailShell v-if="frame()"
               :page="page" :open="open" :loading="loading"
               :can-back="stack.length > 1"
               :hero-bg="heroBg" :poster="posterSrc" :title="head().title"
               :trailer="trailer"
               :theme-song="themeSong" :theme-pending="themePending"
               :provider="prov" :title-chips="titleChips" :meta-line="metaLine"
               :genres="head().genre || []" :summary="head().summary"
               :cast="castList"
               :has-actions="frame().type === 'item'"
               :has-media="frame().type === 'item'"
               :recs="recGrid" :recs-title="t('detail.similarMovies')"
               :recs-sub="recs.length ? t('series.relatedFrom') : ''"
               :recs-owned-label="t('series.inLibrary')"
               @open-rec="openRec($event)"
               @close="close" @back="back" @genre="goGenre">

    <!-- inner breadcrumb of the page-detail (episode): Series › show › season -->
    <template #crumbs>
      <div v-if="epCrumbs.length" class="page-crumbs">
        <template v-for="(cr, i) in epCrumbs" :key="i">
          <span v-if="i" class="pcrumb-sep">›</span>
          <span class="pcrumb" @click="router.push(cr.to)">{{ cr.title }}</span>
        </template>
      </div>
    </template>

    <template #ratings>
      <div v-if="ratingChips.length" class="hero-ratings">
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
      <!-- «Otras formas de ver»: the services with a plugin that stream the
           title elsewhere in the house (the library chip is out: here we
           already are in the library) -->
      <div v-if="whereOthers.length" class="where-row mt-3">
        <span class="hero-note">{{ t('where.title') }}</span>
        <button v-for="s in whereOthers" :key="s.provider_id" class="where-chip"
                :disabled="whereBusy" :title="`${s.name} · ${t(wherePkgKey(s.pkg))}`"
                @click="openWhere(s)">
          <img v-if="s.logo" :src="s.logo" :alt="s.name" />
          <span v-else>{{ s.name }}</span>
        </button>
      </div>
    </template>

    <!-- the tracks travel next to the button: part (if there are several), audio and
         subtitles, and to play; on the page, also favorite and watched -->
    <template #actions="{ page: pg }">
      <v-select v-if="parts().length > 1" v-model="partPath"
                :label="t('play.part')" density="compact" variant="outlined"
                hide-details class="play-select"
                :items="parts().map((p, i) => ({ title: `${t('play.part')} ${i + 1}`, value: p.path }))" />
      <v-select v-if="audioItems().length" v-model="audioLang"
                :label="t('play.audioTrack')" density="compact" variant="outlined"
                hide-details class="play-select"
                :items="[{ title: t('play.default'), value: '' }, ...audioItems()]" />
      <v-select v-if="subTracks().length" v-model="subLang"
                :label="t('play.subTrack')" density="compact" variant="outlined"
                hide-details class="play-select"
                :items="[{ title: t('play.subOff'), value: '' }, ...subTracks()]" />
      <PlayButton :playing="playing" @play="playOnPlayer($event)" />
      <template v-if="pg">
        <v-btn icon variant="text" :color="isFav ? 'error' : undefined"
               :title="t('series.favoritesOnly')" @click="toggleFav">
          <v-icon>{{ isFav ? 'mdi-heart' : 'mdi-heart-outline' }}</v-icon>
        </v-btn>
        <v-btn icon variant="text" :title="t('play.markSeen')" @click="setSeen(true)">
          <v-icon>mdi-check-circle-outline</v-icon>
        </v-btn>
        <v-btn icon variant="text" :title="t('play.markUnseen')" @click="setSeen(false)">
          <v-icon>mdi-eye-off-outline</v-icon>
        </v-btn>
      </template>
      <v-btn v-else variant="text" size="small" class="ml-1"
             :prepend-icon="seen ? 'mdi-check-circle' : 'mdi-check-circle-outline'"
             :color="seen ? 'success' : undefined" @click="toggleSeen">
        {{ seen ? t('play.markUnseen') : t('play.markSeen') }}
      </v-btn>
      <!-- Seerr's request, the SAME button the TMDB detail wears (owner,
           2-ene: «no me gusta el corazón, quiero el mismo botón de
           Request»). On an episode the button opens a menu — this episode,
           its season, or the whole series (owner, 2-ene: «poder solicitar
           la descarga de serie, de temporada o incluso de episodio»);
           movies keep the one-tap request -->
      <v-menu v-if="isEpisode && seerr.configured && !seasonRequested()" offset="y">
        <template #activator="{ props: mp }">
          <v-btn color="primary" variant="flat" v-bind="mp" :loading="requesting"
                 prepend-icon="mdi-bell-plus-outline">
            {{ t('tmdbd.request') }}
          </v-btn>
        </template>
        <v-list density="compact" width="240">
          <v-list-item v-if="epNumber" :title="t('tmdbd.requestEpisode')"
                       @click="requestMedia({ episodes: [{ season: seerrSeason, episode: epNumber }] })" />
          <v-list-item :title="t('tmdbd.requestSeason')"
                       @click="requestMedia({ seasons: [seerrSeason] })" />
          <v-list-item :title="t('tmdbd.requestWhole')" @click="requestMedia({})" />
        </v-list>
      </v-menu>
      <v-btn v-else-if="seerr.configured && !isEpisode && !seerr.requested"
             color="primary" variant="flat"
             prepend-icon="mdi-bell-plus-outline" :loading="requesting"
             :title="t('tmdbd.request')"
             @click="requestMedia()">
        {{ t('tmdbd.request') }}
      </v-btn>
    </template>

    <template #notes>
      <div v-if="selIsPgs()" class="pgs-note">
        <v-icon size="14">mdi-information-outline</v-icon>
        <span>{{ t('play.subPgsNote') }}</span>
      </div>
      <div v-if="prepPct >= 0" class="mt-2">
        <div class="text-caption text-medium-emphasis">
          {{ t('play.subsPreparing', { pct: prepPct }) }}
        </div>
        <v-progress-linear :model-value="prepPct" height="6" rounded
                           color="primary" class="mt-1" />
        <v-btn size="x-small" variant="text" class="mt-1"
               @click="cancelSubPrep">{{ t('play.subsSkip') }}</v-btn>
      </div>
      <div v-if="playMsg" class="text-body-2 play-msg mt-2">{{ playMsg }}</div>
    </template>

    <template #media>
      <MediaDetails :media="frame().item.media || []"
                    :audios="audios()" :subs="subs()"
                    :cached-subs="cachedSubs" :partial-subs="partialSubs"
                    :subs-busy="subsBusy" @reprocess="reprocessSubs" />
    </template>

    <!-- fix match (TMDB) on local files -->
    <template #extra>
      <template v-if="canFix">
        <div class="d-flex align-center flex-wrap mt-1" style="gap: 8px">
          <v-btn size="x-small" variant="text" prepend-icon="mdi-auto-fix"
                 @click="fixOpen = !fixOpen">
            {{ t('detail.fixMatch') }}
          </v-btn>
          <v-chip v-if="head().pinned" size="x-small" variant="tonal" color="primary">
            {{ t('detail.fixPinned') }}
          </v-chip>
        </div>
        <v-card v-if="fixOpen" variant="tonal" class="pa-3 mt-2 fix-panel">
          <div class="d-flex" style="gap: 8px">
            <v-text-field v-model="fixQ" density="compact" variant="outlined"
                          hide-details :loading="fixBusy"
                          :placeholder="t('detail.fixPlaceholder')"
                          @keyup.enter="doFixSearch" />
            <v-btn color="primary" icon="mdi-magnify" :loading="fixBusy"
                   @click="doFixSearch" />
          </div>
          <div v-if="fixResults.length" class="fix-results mt-3">
            <div v-for="r in fixResults" :key="r.kind + ':' + r.tmdb_id"
                 class="fix-row" @click="applyFix(r)">
              <img v-if="r.poster" :src="r.poster" class="fix-poster" alt="" />
              <div v-else class="fix-poster fix-noposter">
                <v-icon size="20">mdi-image-off-outline</v-icon>
              </div>
              <div style="min-width: 0">
                <div class="text-body-2 text-truncate">{{ r.title }}</div>
                <div class="text-caption text-medium-emphasis text-truncate">
                  {{ r.year }} · {{ r.original }} ·
                  {{ t(r.kind === 'tv' ? 'nav.shows' : 'nav.movies') }}
                </div>
              </div>
            </div>
          </div>
          <div v-else-if="!fixBusy && fixQ" class="text-caption text-medium-emphasis mt-2">
            {{ t('detail.fixNone') }}
          </div>
          <v-btn v-if="head().pinned" size="small" variant="text" class="mt-1"
                 @click="applyFix(null)">
            {{ t('detail.fixClear') }}
          </v-btn>
        </v-card>
      </template>
    </template>

    <!-- seasons and episodes: Plex's own navigation -->
    <template #body>
      <template v-if="frame().type === 'show'">
        <div class="stream-head">{{ t('detail.seasons') }}</div>
        <div v-for="s in frame().seasons" :key="s.ratingKey" class="row-click"
             @click="openSeason(s)">
          <v-icon size="18" class="mr-2">mdi-television-classic</v-icon>
          <span>{{ s.title }}</span>
          <v-spacer />
          <v-icon size="16">mdi-chevron-right</v-icon>
        </div>
      </template>
      <template v-if="frame().type === 'season'">
        <div class="stream-head">{{ frame().season.title }}</div>
        <div v-for="e in frame().episodes" :key="e.ratingKey" class="row-click"
             @click="openEpisode(e)">
          <span class="ep-num">{{ e.index }}</span>
          <span class="text-truncate">{{ e.title }}</span>
          <v-spacer />
          <span class="text-caption text-medium-emphasis">
            {{ fmtDuration(e.duration) }}
          </span>
          <v-icon size="16">mdi-chevron-right</v-icon>
        </div>
      </template>
    </template>

    <!-- where each piece of data comes from (page mode asks for it) -->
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

  <!-- page mode with no detail loaded yet: just the bar -->
  <div v-else-if="page" class="pa-4">
    <v-progress-linear indeterminate color="primary" />
  </div>

  <!-- continue where we left off? (the question comes up when pressing play
       with a saved point; switching player from the bar doesn't ask: resumes) -->
  <v-dialog :model-value="!!resumeAsk" max-width="420" persistent>
    <v-card v-if="resumeAsk" :title="t('play.resumeQ')" prepend-icon="mdi-bookmark-check">
      <v-card-text>{{ t('play.resumeSub', { time: fmtResume(resumeAsk.at) }) }}</v-card-text>
      <!-- flex-wrap: three buttons don't fit a phone's 420px dialog — the
           owner's photo (2-ene): «Cancel» was off-screen as «ncel» -->
      <v-card-actions class="flex-wrap justify-end">
        <v-btn variant="text" @click="resumeAsk = null">{{ t('common.cancel') }}</v-btn>
        <v-btn variant="text" prepend-icon="mdi-skip-forward"
               @click="playOnPlayer(resumeAsk.player, 0)">{{ t('play.startOver') }}</v-btn>
        <v-btn color="primary" variant="flat" prepend-icon="mdi-play"
               @click="playOnPlayer(resumeAsk.player, resumeAsk.at)">
          {{ t('play.resumeBtn') }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
/* styles of the slot content: they travel with this caller because the slot
   is compiled here (page-crumbs, ratings, track selectors, warnings,
   fix-match, seasons/episodes, related titles and providers).
   section-head and page-body are duplicated from the shell: own blocks use them */
.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 2px; }
.page-body { padding: 0; }
.page-crumbs { display: flex; align-items: center; flex-wrap: wrap;
  font-size: 13px; color: #b8b8b8; margin-bottom: 6px; min-width: 0; }
.pcrumb { cursor: pointer; white-space: nowrap; }
.pcrumb:hover { color: #fff; text-decoration: underline; }
.pcrumb-sep { margin: 0 6px; opacity: 0.45; }

.hero-ratings { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 12px; }
/* «Otras formas de ver» en la ficha local: la misma banda de la del plugin */
.where-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.hero-note { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.where-chip {
  display: inline-flex; align-items: center; gap: 4px; height: 26px; padding: 0 6px;
  border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 6px;
  background: rgba(0, 0, 0, 0.35); color: #fff; cursor: pointer; font-size: 12px;
}
.where-chip:disabled { opacity: 0.6; cursor: default; }
.where-chip img { height: 20px; width: 20px; object-fit: contain; border-radius: 4px; }
.rating-chip { display: inline-flex; align-items: center; gap: 6px;
  background: rgba(0, 0, 0, 0.45); border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 8px; padding: 4px 10px; font-size: 13px;
  color: inherit; text-decoration: none; }
a.rating-chip:hover { border-color: #03a9f4; color: #fff; }
.rating-chip b { font-size: 14px; }
.rating-sub { color: rgba(var(--v-theme-on-surface), 0.62); font-size: 11.5px; }

.play-select { max-width: 170px; }
/* compact + floating label: the label's gap stretches the field; without
   it (as here) the block measures less than the button next to it */
.play-select :deep(.v-field) { min-height: 40px; }
.pgs-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 6px;
  font-size: 12px;
  color: #e0b34c;
  max-width: 420px;
}
.play-msg { color: #8fd19e; }
.stream-head {
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: rgba(var(--v-theme-on-surface), 0.62);
  margin: 18px 0 6px;
  display: flex;
  align-items: center;
}
.row-click {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 8px;
  border-radius: 8px;
  cursor: pointer;
  font-size: 14px;
}
.row-click:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.ep-num {
  width: 26px;
  color: rgba(var(--v-theme-on-surface), 0.62);
  font-variant-numeric: tabular-nums;
}

/* "fix match" panel: results stacked with mini-poster */
.fix-panel { border-radius: 10px; }
.fix-results { max-height: 300px; overflow-y: auto; }
.fix-row {
  display: flex; align-items: center; gap: 10px;
  padding: 6px 8px; border-radius: 8px; cursor: pointer;
}
.fix-row:hover { background: rgba(3, 169, 244, 0.12); }
.fix-poster {
  width: 40px; height: 60px; object-fit: cover; border-radius: 4px;
  background: rgba(var(--v-theme-on-surface), 0.07); flex: none;
}
.fix-noposter { display: flex; align-items: center; justify-content: center;
                color: rgba(255, 255, 255, 0.3); }

.section-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); margin-bottom: 10px; }
.rec-section { padding-top: 8px; }

.provider-list { border-top: 1px solid rgba(var(--v-theme-on-surface), 0.12); }
.provider-row { display: flex; gap: 16px; align-items: flex-start;
  padding: 14px 8px; border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.12); }
.provider-icon { color: rgba(var(--v-theme-on-surface), 0.62); margin-top: 2px; }
.provider-main { min-width: 0; }
.provider-title { font-size: 14px; }
.provider-uri { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); word-break: break-all;
  text-decoration: none; }
a.provider-uri:hover { color: #03a9f4; }
</style>
