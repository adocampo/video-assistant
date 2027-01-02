<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import { seenFor, progressPct, bulkWatch, fileKey } from '../lib/watch'
import { useSeriesState } from '../lib/libstate'
import { gsettings } from '../lib/settings'
import { toolbarMenu } from '../lib/toolbar'
import { loadPluginSources } from '../lib/plugins'
import { fichaQuery } from '../lib/pluginficha'
import { interleave, freshItems, pageMore, showFallbackButton, withTimeout,
         pluginRound, nativeInPlay } from '../lib/mixgrid'
import { filterRows, CANON, canonicalOf, toCanonical } from '../lib/genres'
import { parseFilterQuery, buildFilterQuery } from '../lib/filters'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'
import ProviderBadge from '../components/ProviderBadge.vue'
import SourceIcon from '../components/SourceIcon.vue'

// MA's 'Artists' screen, catalog version: a poster grid with a search box and
// the usual options menu (multiple selection, genres, favorites, provider,
// sort and view mode). It serves Series (click opens the series detail) and
// Movies (click opens the usual item detail, with playback).

const props = defineProps({ kind: { type: String, default: 'show' } })
const isShow = computed(() => props.kind !== 'movie')
// i18n keys by type (series.* / movies.*)
const K = computed(() => (props.kind === 'movie' ? 'movies' : 'series'))

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const detail = ref(null)     // movies: { libId, ratingKey } → ItemDetailDialog

const libs = ref([])        // libraries of our type (show/movie)
// plugin providers that bring content of this type (tve_movies in Movies,
// tve_series in Series…): their browse() answers the grid and the box
const pluginSources = ref([])
// The face of a plugin provider: the icon the plugin itself ships (resolved
// through the registry by plugin id; the puzzle is only the fallback). The
// view has the plugin id beside the provider id, so no badge has to guess.
function pluginFace(id) {
  const src = pluginSources.value.find((p) => p.id === id)
  return { pluginId: src?.pluginId || id || '', name: src?.title || '' }
}
const pdetail = ref(null)        // {item, provider, pluginId} plugin detail
// one cursor per plugin source in play — { fetched, more, failed } — so the
// infinite scroll chains pages of every active source, one provider or many
const plug = ref({})
// the round the owner is waiting on: true while the plugin sources of the
// round are still answering (owner, 2-ene: «cuando se aplique un filtro,
// que aparezca un spinner para saber que está intentando obtener videos de
// Disney» — the plugin pages used to land in silence, minutes after the
// native grid painted)
const plugBusy = ref(false)
// the fallback button only speaks when the observer can't (or a page failed)
const ioOk = typeof IntersectionObserver !== 'undefined'
const PLUGIN_TIMEOUT = 8000      // a slow provider can't freeze the native grid
const items = ref([])
const total = ref(0)
const loading = ref(false)
// Vuetify's clearable-field "x" sets the model to NULL, not '': without this
// normalization any q.value.trim() blows up mid-render and the whole component
// disappears from the screen (search box included)
const qRaw = ref('')
const q = computed({ get: () => qRaw.value, set: (v) => { qRaw.value = v ?? '' } })
const broken = ref(new Set())
const sentinel = ref(null)
const PAGE = 60
let start = 0
let loadGen = 0        // counts load() calls: discards orphan pages

// --- persisted preferences (like MA) ---
const view = ref(localStorage.getItem(`vass-${props.kind}-view`) || 'grid')
const sortKey = ref(localStorage.getItem(`vass-${props.kind}-sort`) || 'title')
const SORTS = [
  { key: 'title', plex: 'title:sort', label: () => t(`${K.value}.sortTitle`) },
  { key: 'titleDesc', plex: 'title:desc', label: () => t(`${K.value}.sortTitleDesc`) },
  { key: 'added', plex: 'addedAt:desc', label: () => t(`${K.value}.sortAdded`) },
  { key: 'addedDesc', plex: 'addedAt:sort', label: () => t(`${K.value}.sortAddedDesc`) },
  { key: 'lastPlayed', plex: 'lastViewedAt:desc', label: () => t(`${K.value}.sortLastPlayed`) },
  { key: 'lastPlayedDesc', plex: 'lastViewedAt:sort', label: () => t(`${K.value}.sortLastPlayedDesc`) },
  { key: 'playCount', plex: 'viewCount:desc', label: () => t(`${K.value}.sortPlayCount`) },
  { key: 'playCountDesc', plex: 'viewCount:sort', label: () => t(`${K.value}.sortPlayCountDesc`) },
]
// "descending" direction of each criterion when re-sorting on the client
const DESC_KEYS = new Set(['titleDesc', 'added', 'lastPlayed', 'playCount'])
const plexSort = computed(
  () => (SORTS.find((s) => s.key === sortKey.value) || SORTS[0]).plex)

// --- filters (owner, 19-dic: cumulative source badges like the TV guide,
// multi-genre, and everything inside a «Filtros» panel invisible until the
// click; the state rides the route query so F5 and pasted links paint the
// same grid) ---
const selLibs = ref(new Set())     // native library ids; empty = no native pick
const selPlugs = ref(new Set())    // plugin provider ids; empty = no plugin pick
const showFilters = ref(false)     // the «Filtros» panel: invisible until clicked
const genresSel = ref([])     // genre titles (Plex's id varies per library)
const favOnly = ref(false)
const genresByLib = ref({})   // libId -> [{key, title}]
const favorites = ref([])
const favKeys = computed(() => new Set(favorites.value.map((f) => f.item_key)))

const filtersOn = computed(() =>
  selLibs.value.size > 0 || selPlugs.value.size > 0
  || genresSel.value.length > 0 || favOnly.value)
// the plugin sources answering this round (pure rule in mixgrid): the ones
// picked, or every navigable of the type with nothing picked; a genre filter
// doesn't bench them — their rows are cut by the genre field they carry
const roundPlugs = computed(() => pluginRound(pluginSources.value, {
  selPlugs: [...selPlugs.value], selLibs: [...selLibs.value],
}))
// who the busy strip names while the round is in the air
const plugNames = computed(() =>
  roundPlugs.value.map((s) => s.title || s.id).join(' · '))
const nativePlay = computed(() => nativeInPlay({
  selPlugs: [...selPlugs.value], selLibs: [...selLibs.value],
}))

const targetLibs = computed(() =>
  selLibs.value.size ? libs.value.filter((l) => selLibs.value.has(l.id)) : libs.value)

// one chip per CONCEPT (lib/genres CANON): the raw zoo of the libraries —
// «Family»/«Familia»/«Kids + Family»/«Dibujos animados»… — folds into it,
// and only concepts some library can actually answer become chips
const genreChoices = computed(() => {
  const s = new Set()
  for (const l of libs.value)
    for (const g of genresByLib.value[l.id] || [])
      for (const k of canonicalOf(g.title)) s.add(k)
  return [...s].sort((a, b) => glabel(a).localeCompare(glabel(b)))
})
const glabel = (g) => CANON.find((c) => c.k === g)?.[locale.value === 'es' ? 'es' : 'en'] ?? g
// Plex keys of the chosen concepts in that library: one list per concept
// (a concept may wear several raw tags at home: Infantil IS Kids IS
// «Kids + Family»); null if the library misses any — with AND semantics no
// item of it could satisfy them. Plex only intersects repeated genres, so
// the synonyms of one concept become OR by fanning one request per combo
function genreKeysPerLib(libId) {
  if (!genresSel.value.length) return [[]]
  const lists = genresSel.value.map((g) => {
    const list = genresByLib.value[libId] || []
    return list.filter((x) => canonicalOf(x.title).includes(g)).map((x) => x.key)
  })
  return lists.some((l) => !l.length) ? null : lists
}
function keyCombos(lists) {
  let combos = [[]]
  for (const l of lists) {
    if (!l.length) continue   // no genre picked (the [[]] case): nothing to
                              // multiply — folding it would erase the only
                              // combo and fetchPage would request nothing
    const next = []
    for (const c of combos) for (const k of l) next.push([...c, k])
    combos = next
    if (combos.length > 6) return [lists.map((x) => x[0])]   // too many
  }                                                       // synonyms:
  return combos                                           // the main one
}
function libName(id) {
  const l = libs.value.find((x) => x.id === id)
  if (!l) return ''
  return l.server ? `${l.title} (${l.server})` : l.title
}
// origin badge per library (PLEX / NFS / SMB / LOCAL… on each poster)
const libProv = computed(() =>
  Object.fromEntries(libs.value.map((l) => [l.id, l.source_kind || 'other'])))

// secondary line of each card/row: year · (duration in movies) · genres
function subLine(it) {
  return [
    it.year || it.program_type || '',
    isShow.value ? '' : fmtDuration(it.duration),
    (it.genre || []).slice(0, 3).join(', '),
  ].filter(Boolean).join(' · ')
}

// --- favorites as items (local instant view, without going through Plex) ---
function favItem(f) {
  const [, libId, ratingKey] = f.item_key.split(':')
  return { library_id: Number(libId), ratingKey, title: f.title,
           year: f.year, thumb: f.thumb, kind: props.kind }
}
const favList = computed(() => {
  const needle = q.value.trim().toLowerCase()
  return favorites.value
    .filter((f) => f.item_key.startsWith('plex:'))   // the plugin ones live in their detail
    .filter((f) => f.kind === props.kind)
    .map(favItem)
    .filter((it) => !selLibs.value.size || selLibs.value.has(it.library_id))
    .filter((it) => !needle || (it.title || '').toLowerCase().includes(needle))
    .sort((a, b) => (a.title || '').localeCompare(b.title || ''))
})

const shown = computed(() => (favOnly.value ? favList.value : items.value))
// native progress of the mixed grid: `total` only counts the libraries, so
// the plugin items woven in must not inflate the comparison (or the native
// pages would stop before the library is over)
const nativeCount = computed(() =>
  items.value.reduce((n, it) => n + (it._plugin ? 0 : 1), 0))
const hasMore = computed(() =>
  !favOnly.value && !q.value.trim() && nativeCount.value < total.value)

// --- multiple selection ---
const selectMode = ref(false)
const selected = ref(new Set())
const keyOf = (it) => it._plugin
  ? `plugin:${it._plugin}:${it.ref}`
  : `plex:${it.library_id}:${it.ratingKey}`

// watched state in the grid: movies = VASS state (with Plex's viewCount as
// fallback); series = Plex's report of its episodes (viewedLeafCount over
// leafCount), which is the only thing we have at series level
function cardSeen(it) {
  if (isShow.value)
    // VASS state rules (bulk writes one row for the series); if VASS doesn't
    // know, Plex's report: all its episodes watched
    return seenFor(keyOf(it), it.leafCount > 0 && (it.viewedLeafCount || 0) >= it.leafCount)
  // on files, watching is stored under file:{src}:{path}, not by ratingKey
  if (it._fs) return seenFor(fileKey(it._fs.src, it._fs.path))
  return seenFor(keyOf(it), it.viewCount)
}
function cardPct(it) {
  if (isShow.value) {
    if (!it.leafCount || !it.viewedLeafCount) return 0
    return Math.round((it.viewedLeafCount / it.leafCount) * 100)
  }
  return progressPct(it._fs ? fileKey(it._fs.src, it._fs.path) : keyOf(it))
}

function sortItems(list) {
  const k = sortKey.value
  const val = (it) => {
    const lk = k.toLowerCase()
    if (lk.startsWith('title')) return (it.title || '').toLowerCase()
    if (lk.startsWith('added')) return it.addedAt || 0
    if (lk.startsWith('lastplayed')) return it.lastViewedAt || 0
    return it.viewCount || 0
  }
  const dir = DESC_KEYS.has(k) ? -1 : 1
  return [...list].sort((a, b) => (val(a) > val(b) ? dir : val(a) < val(b) ? -dir : 0))
}

// --- loading: fan-out per library (each provider sorts on its own and we
// re-sort the merged on the client). Multi-genre = AND: Plex already intersects
// the repeated genre parameter, so we pass it as-is ---
async function fetchPage(from) {
  const reqs = []
  for (const l of targetLibs.value) {
    const per = genreKeysPerLib(l.id)
    if (per === null) continue
    for (const combo of keyCombos(per)) {
      reqs.push(api.get(`/api/libraries/${l.id}/items`,
        { start: from, size: PAGE, sort: plexSort.value, genre: combo.join(','),
          lang: locale.value }).then((d) => ({ id: l.id, d })))
    }
  }
  // allSettled: one library down (source just deleted, NAS unmounted…)
  // must not empty the grid of the others
  const res = await Promise.allSettled(reqs)
  const seen = new Set()
  const items = []
  const perLib = {}
  for (const r of res) {
    if (r.status !== 'fulfilled') continue
    const { id, d } = r.value
    for (const it of d.items) {
      const k = `${id}:${it.ratingKey}`
      if (seen.has(k)) continue          // OR siblings: same item, two tags
      seen.add(k)
      it.library_id = id
      items.push(it)
    }
    perLib[id] = Math.max(perLib[id] || 0, d.total)
  }
  return {
    items,
    total: Object.values(perLib).reduce((s, v) => s + v, 0),
  }
}

// "in library": a glance at what sits behind each card. The tmdb→item index
// is built by the server (cached); here we just read it once and look up by
// the tmdb:// guid each card already carries.
const libIndex = ref({})
const libKind = computed(() => (props.kind === 'show' ? 'tv' : 'movie'))
function inLib(it) {
  const g = (it.guids || []).find((x) => x.startsWith('tmdb://'))
  return g ? libIndex.value[`${libKind.value}:${g.slice(7)}`] : null
}
async function loadLibIndex() {
  try { libIndex.value = await api.get('/api/inlibrary', { all: 1 }) }
  catch { libIndex.value = {} }
}
// "in library" has nuances: partial (purple) or dead (red). The server
// computes them in one trip; the badge just paints the result
const libState = useSeriesState()
function tmdbOf(it) {
  const g = (it.guids || []).find((x) => x.startsWith('tmdb://'))
  return g ? g.slice(7) : ''
}
watch([shown, libIndex], ([list]) => {
  if (!isShow.value || !list.length) return
  libState.check(list.filter((it) => !it._plugin).map((it) =>
    [tmdbOf(it), libIndex.value[`tv:${tmdbOf(it)}`]?.seasons]))
})
function libBadge(it) {
  const st = libState.states[tmdbOf(it)]
  if (!st) return { color: 'success', title: 'series.inLibrary' }
  if (st.state === 'canceled')
    return st.complete ? { color: '#ff9800', title: 'series.inLibrary' }
                       : { color: '#ef5350', title: 'series.partiallyDownloaded' }
  if (st.state === 'airing')
    return st.complete ? { color: '#2196f3', title: 'series.inLibrary' }
                       : { color: '#7c4dff', title: 'series.partiallyDownloaded' }
  return st.complete ? { color: 'success', title: 'series.inLibrary' }
                     : { color: '#7c4dff', title: 'series.partiallyDownloaded' }
}

async function load() {
  const gen = ++loadGen
  loading.value = true
  start = 0
  plug.value = {}
  plugBusy.value = false
  try {
    if (favOnly.value) {
      items.value = []
      total.value = favList.value.length
    } else if (q.value.trim()) {
      await loadSearch(gen)
    } else {
      await loadShowcase(gen)
    }
  } catch {
    if (gen === loadGen) { items.value = []; total.value = 0 }
  } finally {
    // the pump after the flag drops: a search round awaits its plugin weave
    // inside the try, so its own pump ran while `loading` still stood — if
    // the foot is already in reach, the next pages must chain anyway
    if (gen === loadGen) { loading.value = false; pump(gen) }
  }
}

// the showcase: native pages + the plugin round woven in. With no source
// picked the grid mixes everything (owner, 19-dic: a navigable source shows
// up without the user activating it); with sources picked the grid belongs
// to those sources alone. A genre filter filters the plugins too (owner,
// 20-dic): their rows arrive and the house cuts them by the genre field they
// carry — a row without genre data doesn't enter (better out than lying)
async function loadShowcase(gen) {
  if (nativePlay.value) {
    try {
      const d = await fetchPage(0)
      if (gen !== loadGen) return
      items.value = sortItems(d.items)
      total.value = d.total
      prefetchRest(gen)      // the rest goes in the background, without waiting for the scroll
    } catch {
      if (gen !== loadGen) return
      items.value = []
      total.value = 0
    }
  } else {
    // the grid belongs to the picked plugins alone: the rows of the round
    // that just died (natives, or providers the owner just unchecked) must
    // NOT survive under the new badge — the owner's 20-dic bug: Clan picked,
    // the grid still mixed all of Plex under the filled badge
    items.value = []
    total.value = 0
  }
  if (roundPlugs.value.length) weavePluginPages(startPluginFan(roundPlugs.value), gen)
}

// the search: native + the plugin round IN PARALLEL (the browse calls start
// before we await the native answer) and their rows weave in when they
// arrive. The box searches inside the picked sources — with a single plugin
// picked it searches only in it, exactly as the old single-provider grid did
// (owner, 19-dic); with only native libraries picked, /api/search filtered
// to them answers alone
async function loadSearch(gen) {
  const needle = q.value.trim()
  const plugs = roundPlugs.value
  const fan = plugs.length ? startPluginFan(plugs) : null
  if (nativePlay.value) {
    try {
      const d = await api.get('/api/search', { q: needle })
      if (gen !== loadGen) return
      let out = d.items.filter((i) => i.kind === props.kind)
      if (selLibs.value.size) out = out.filter((i) => selLibs.value.has(i.library_id))
      // the same normalized cut as the plugin rows: «Acción» also fits a row
      // tagged «Acción y Aventura» (lib/genres)
      out = filterRows(out, genresSel.value)
      items.value = sortItems(out)
      total.value = items.value.length
    } catch {
      if (gen !== loadGen) return
      items.value = []
      total.value = 0
    }
  } else {
    // same rule as the showcase: with only plugins picked, the old rows
    // (natives or other providers) don't get to stay in the results
    items.value = []
    total.value = 0
  }
  // native paints first (it's fast and its answer is complete); the
  // plugin pages join when they land, each on its own timeout
  if (fan) await weavePluginPages(fan, gen, needle)
}

function pluginBrowse(pid, offset, limit = 100) {
  // one genre rides to the source as its Spanish name (the providers are
  // Spanish catalogs; the canonical key is internal): providers that
  // declare the keyword filter at home and answer genre_filtered; the rest
  // get their rows cut client-side (lib/genres). Multiple genres are AND —
  // the source contract is one name, so the cut stays in the house
  const g = genresSel.value.length === 1
    ? (CANON.find((c) => c.k === genresSel.value[0])?.es ?? genresSel.value[0])
    : ''
  return api.get(`/api/plugins/browse/${encodeURIComponent(pid)}`,
    { q: q.value.trim(), limit, offset, genre: g })
}
const wrapPlugin = (it, pid) => ({
  ...it, _plugin: pid, thumb: it.poster, duration: it.duration_ms || 0,
})
const pluginKey = (pid) => (it) => `plugin:${pid}:${it.ref}`
function plugMoreSources() {
  return pluginSources.value.filter((s) => {
    const st = plug.value[s.id]
    return st && st.more && !st.failed
  })
}

// the sentinel is still within reach after an append (short page, or the
// plugin pages just landed): chain the next round without waiting for a
// scroll event that will never come — IntersectionObserver only speaks on
// a change of intersection
function pump(gen) {
  if (gen !== loadGen || loading.value) return
  const el = sentinel.value
  if (el && el.getBoundingClientRect().top <= window.innerHeight + 600) loadMore()
}

// first page of the plugin sources in play: the calls START here, in
// parallel with whatever the caller is awaiting (the native grid or the
// native search), each provider on its own timeout so a slow one can't
// freeze the rest. The cursors are planted up front: the infinite scroll
// chains from them even if this round ends up orphan
function startPluginFan(srcs) {
  if (!srcs.length) { plugBusy.value = false; return null }
  plugBusy.value = true
  for (const s of srcs)
    plug.value[s.id] = { fetched: 0, more: false, failed: false, trusted: false }
  return Promise.all(srcs.map((s) =>
    withTimeout(pluginBrowse(s.id, 0, PAGE), PLUGIN_TIMEOUT)
      .then((d) => ({ id: s.id, d }))
      .catch(() => ({ id: s.id, fail: true }))))
}

// weave the fan's first pages into the grid: every source that answered
// gets its rows woven in; a slow or dead provider drops out of the round
// with no drama for the rest. `needle` pins the round to the query that
// started the fan: if the box changed in the meantime, this batch is orphan
// (the native rows are already painted — the plugins must not sneak into a
// grid that no longer asks for them)
async function weavePluginPages(jobs, gen, needle = '') {
  const res = await jobs
  if (gen === loadGen) plugBusy.value = false
  if (gen !== loadGen || favOnly.value || q.value.trim() !== needle) return
  const batches = []
  for (const r of res) {
    const st = plug.value[r.id]
    if (!st) continue
    if (r.fail) { st.failed = true; continue }
    const got = r.d.items || []
    st.fetched = got.length
    st.more = pageMore(r.d, got.length)
    // the provider filtered at the source (genre_filtered): its word is the
    // truth; otherwise the house cuts the rows by their genre field
    st.trusted = !!r.d.genre_filtered
    const kept = filterRows(got, genresSel.value, st.trusted)
    batches.push(freshItems(items.value, kept, pluginKey(r.id))
      .map((it) => wrapPlugin(it, r.id)))
  }
  if (batches.length) items.value = [...items.value, ...interleave(batches)]
  pump(gen)
}

// the «load more» fallback over the plugin round (no observer, or a failed
// page asking for a deliberate retry): the click clears the failures and
// loadMore chains every source again
const plugFallback = computed(() => {
  const sts = Object.values(plug.value)
  return showFallbackButton({
    more: sts.some((s) => s.more),
    failed: sts.some((s) => s.failed),
    ioOk,
  })
})
function retryPlugs() {
  for (const st of Object.values(plug.value)) st.failed = false
  loadMore()
}

// the sentinel's round: the next page of every source still promising one —
// native libraries and plugin providers alike (owner, 19-dic: the infinite
// scroll chains pages of ALL the active sources). One all-parallel batch,
// zero duplicates against what the grid already holds, sources woven so the
// mix stays even. `plugins=false` is the native prefetch: plugin pages wait
// for the scroll, we don't hammer third-party catalogs in the background.
async function loadMore(plugins = true) {
  if (loading.value) return
  if (favOnly.value) return
  // while searching the native answer is complete (hasMore is false): what
  // chains here are the plugin sources' own pages (owner, 19-dic: the box's
  // results scroll like the default grid, page by page per source)
  const nativeWanted = hasMore.value
  const plugs = plugins ? plugMoreSources() : []
  if (!nativeWanted && !plugs.length) return
  const gen = loadGen
  loading.value = true
  try {
    const jobs = []
    if (nativeWanted) {
      jobs.push(fetchPage(start + PAGE)
        .then((d) => ({ native: d })).catch(() => ({ nativeFail: true })))
    }
    for (const s of plugs) {
      jobs.push(withTimeout(pluginBrowse(s.id, plug.value[s.id].fetched, PAGE),
                            PLUGIN_TIMEOUT)
        .then((d) => ({ pid: s.id, d }))
        .catch(() => ({ pid: s.id, fail: true })))
    }
    const res = await Promise.all(jobs)
    if (gen !== loadGen) return        // load() restarted the grid: out
    const batches = []
    for (const r of res) {
      if (r.native) {
        start += PAGE                  // committed only once the page is in hand
        total.value = r.native.total
        // the server may have added/removed dedups between pages (the window
        // shifts): filter out what we already have. Each page arrives in the
        // server's order, so sorting the fresh is enough — the whole list
        // must NOT be re-sorted: plugin rows keep the provider's own order
        batches.push(sortItems(freshItems(items.value, r.native.items, keyOf)))
      } else if (r.fail) {
        if (plug.value[r.pid]) plug.value[r.pid].failed = true  // drops out
      } else {
        const st = plug.value[r.pid]
        const got = r.d.items || []
        st.fetched += got.length
        st.more = pageMore(r.d, got.length)
        if (r.d.genre_filtered !== undefined) st.trusted = !!r.d.genre_filtered
        const kept = filterRows(got, genresSel.value, st.trusted)
        batches.push(freshItems(items.value, kept, pluginKey(r.pid))
          .map((it) => wrapPlugin(it, r.pid)))
      }
    }
    items.value = [...items.value, ...interleave(batches)]
  } finally {
    if (gen === loadGen) { loading.value = false; pump(gen) }
  }
}

// --- background prefetch: with the first page on screen we keep asking for
//     pages on our own, without waiting for the user to reach the end; at the
//     end the whole library is in the grid (and in the server's cache).
//     Native only: the plugin pages wait for the real scroll ---
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
async function prefetchRest(gen) {
  let fails = 0
  while (gen === loadGen && hasMore.value) {
    await sleep(350)                   // breathe between pages: don't hammer
    if (gen !== loadGen || !hasMore.value) return
    if (loading.value) continue        // the sentinel is ahead: wait
    const before = items.value.length
    await loadMore(false)
    if (items.value.length === before && ++fails >= 3) return
  }
}

// --- favorites ---
async function loadFavorites() {
  try {
    const r = await api.get('/api/favorites')
    favorites.value = Array.isArray(r) ? r : []
  } catch { favorites.value = [] }
}
async function toggleFav(it) {
  const key = keyOf(it)
  try {
    if (favKeys.value.has(key)) {
      await api.delete(`/api/favorites?item_key=${encodeURIComponent(key)}`)
    } else {
      await api.post('/api/favorites', { item_key: key, kind: props.kind,
        title: it.title, year: it.year, thumb: it.thumb })
    }
    await loadFavorites()
  } catch { /* what to do */ }
}
async function favoriteSelected() {
  const pool = [...items.value, ...favList.value]
  for (const key of selected.value) {
    const it = pool.find((x) => keyOf(x) === key)
    if (!it) continue
    await api.post('/api/favorites', { item_key: key, kind: props.kind,
      title: it.title, year: it.year, thumb: it.thumb }).catch(() => {})
  }
  await loadFavorites()
  selected.value = new Set()
}

// mark the selection watched/unwatched: we group by library (the grid may mix
// several) and each group goes to its bulk. Series and seasons expand to
// episodes on the server.
async function watchSelected(watched) {
  const byLib = {}
  for (const key of selected.value) {
    const [, lib, ...rest] = key.split(':')
    ;(byLib[lib] ||= []).push(rest.join(':'))
  }
  for (const [lib, keys] of Object.entries(byLib)) {
    await bulkWatch(lib, keys, watched).catch(() => {})
  }
  selected.value = new Set()
}

// --- menu actions ---
function setView(v) { view.value = v; localStorage.setItem(`vass-${props.kind}-view`, v) }
function setSort(k) {
  sortKey.value = k
  localStorage.setItem(`vass-${props.kind}-sort`, k)
  load()
}
function syncQuery() {
  router.replace({ query: buildFilterQuery({
    libs: selLibs.value, plugins: selPlugs.value,
    genres: genresSel.value, fav: favOnly.value,
  }) })
}
// the source badges are cumulative (owner, 19-dic): every click adds or
// removes one source; nothing selected means all of them (the mixed
// showcase). Picking a plugin retires favorites (favorites are a native
// libraries thing)
function toggleLib(id) {
  const s = new Set(selLibs.value)
  s.has(id) ? s.delete(id) : s.add(id)
  selLibs.value = s
  syncQuery()
  load()
}
function togglePlug(id) {
  const s = new Set(selPlugs.value)
  s.has(id) ? s.delete(id) : s.add(id)
  selPlugs.value = s
  favOnly.value = false        // favorites: native-libraries thing
  syncQuery()
  load()
}
function setGenres(list) { genresSel.value = list; syncQuery(); load() }
function toggleGenre(g) {
  const s = new Set(genresSel.value)
  s.has(g) ? s.delete(g) : s.add(g)
  setGenres([...s])
}
function setFav(v) { favOnly.value = v; syncQuery(); load() }

function onCard(it) {
  if (selectMode.value) {
    const key = keyOf(it)
    const s = new Set(selected.value)
    s.has(key) ? s.delete(key) : s.add(key)
    selected.value = s
    return
  }
  if (it._plugin) {
    // every plugin item gets the card (Play-on with the screen chooser):
    // page or popup follows the global movieDetail setting, like Plex
    // movies; a provider without detail() gets the card built from the row
    const src = pluginSources.value.find((p) => p.id === it._plugin)
    if (!src) return
    if (gsettings.value.movieDetail !== 'popup') {
      router.push({ path: `/plugin-ficha/${src.pluginId}/${it._plugin}`,
                    query: fichaQuery(it) })
      return
    }
    pdetail.value = { item: it, provider: it._plugin, pluginId: src.pluginId }
    return
  }
  if (isShow.value) router.push(`/series/${it.library_id}/${it.ratingKey}`)
  else if (gsettings.value.movieDetail !== "popup")
    router.push(`/movie/${it.library_id}/${it.ratingKey}`)
  else detail.value = { libId: it.library_id, ratingKey: it.ratingKey }
}
function toggleSelectMode() {
  selectMode.value = !selectMode.value
  if (!selectMode.value) selected.value = new Set()
}

// --- toolbar menu (the three dots, like on MA): the filters moved to their
// own «Filtros» panel (owner, 19-dic), the menu keeps the rest ---
const menuItems = computed(() => [
  { icon: 'mdi-format-list-checkbox', label: t(`${K.value}.selectMultiple`),
    checked: selectMode.value, onClick: toggleSelectMode },
  { icon: 'mdi-refresh', label: t(`${K.value}.refresh`),
    onClick: async () => {
      // reloading our proxy is pointless if Plex still has stale data:
      // each provider has to be asked to really re-scan. Plex answers
      // instantly and scans in the background, so we reload the grid a couple
      // of times with patience instead of faking an await
      window.dispatchEvent(new CustomEvent('vass:toast',
        { detail: t(`${K.value}.refreshing`) }))
      window.dispatchEvent(new CustomEvent('vass:busy', { detail: { on: true } }))
      await Promise.all(targetLibs.value.map((l) =>
        api.post(`/api/libraries/${l.id}/refresh`).catch(() => {})))
      loadGenres()
      setTimeout(load, 2500)
      setTimeout(() => {
        load()
        window.dispatchEvent(new CustomEvent('vass:busy', { detail: { on: false } }))
      }, 9000)
    } },
  { icon: 'mdi-sort-alphabetical-ascending', label: t(`${K.value}.sortOptions`),
    children: SORTS.map((s) => ({ label: s.label(), checked: sortKey.value === s.key,
      onClick: () => setSort(s.key) })) },
  { icon: 'mdi-view-grid-outline', label: t(`${K.value}.viewMode`), children: [
    { label: t(`${K.value}.viewList`), checked: view.value === 'list', onClick: () => setView('list') },
    { label: t(`${K.value}.viewGrid`), checked: view.value === 'grid', onClick: () => setView('grid') },
    { label: t(`${K.value}.viewCompact`), checked: view.value === 'compact', onClick: () => setView('compact') },
  ] },
])
watchEffect(() => { toolbarMenu.value = { items: menuItems.value } })

// debounced search box: ~300 ms of silence since the last keystroke before
// the round fires (owner, 19-dic: a fan-out per typed character makes
// writing the query hurt)
let deb = null
watch(q, () => { clearTimeout(deb); deb = setTimeout(load, 300) })

// query → state: if only our route's query changes (genre chip from the
// dialog, browser back button), Vue reuses the component and onMounted/init
// don't run again: the filters have to be re-applied by hand. Same when
// jumping between /series and /movies: sharing a component, the router
// reuses the instance, and with a new kind the whole catalog has to restart
// (libraries, genres, favorites, view preferences).
const sameList = (a, b) => a.length === b.length && a.every((x) => b.includes(x))
const sameSet = (a, b) => a.size === b.size && [...a].every((x) => b.has(x))
// a pasted link may name sources this view doesn't have (dead library, other
// kind's provider): they validate away and the grid paints what survives
const validFilters = (query) => {
  const f = parseFilterQuery(query)
  return {
    libs: new Set([...f.libs].filter((id) => libs.value.some((l) => l.id === id))),
    plugins: new Set([...f.plugins].filter((id) => pluginSources.value.some((p) => p.id === id))),
    genres: toCanonical(f.genres),
    fav: f.fav,
  }
}
let mountedKind = props.kind
watch([() => props.kind, () => route.fullPath], async () => {
  if (route.path !== (isShow.value ? '/series' : '/movies')) return
  if (props.kind !== mountedKind) {
    mountedKind = props.kind
    clearTimeout(deb)
    q.value = ''
    detail.value = null
    view.value = localStorage.getItem(`vass-${props.kind}-view`) || 'grid'
    sortKey.value = localStorage.getItem(`vass-${props.kind}-sort`) || 'title'
    selectMode.value = false
    selected.value = new Set()
    broken.value = new Set()
    // the old grid must not stay half-updated while the new data arrives:
    // it feels like the change did nothing. With the list empty and loading,
    // the blue bar on top comes up just like on the first load (which is what
    // one expects to see when clicking in the menu)
    items.value = []
    total.value = 0
    await init()
    return
  }
  const f = validFilters(route.query)
  if (sameSet(f.libs, selLibs.value) && sameSet(f.plugins, selPlugs.value)
      && sameList(f.genres, genresSel.value) && f.fav === favOnly.value)
    return // the one changing the query is us (syncQuery): nothing to do
  selLibs.value = f.libs
  selPlugs.value = f.plugins
  genresSel.value = f.genres
  favOnly.value = f.fav
  load()
})

async function loadGenres() {
  const entries = await Promise.all(libs.value.map(async (l) => {
    try {
      const g = await api.get(`/api/libraries/${l.id}/genres`)
      return [l.id, Array.isArray(g) ? g : []]
    } catch { return [l.id, []] }
  }))
  genresByLib.value = Object.fromEntries(entries)
}

// infinite scroll
let io = null
async function init() {
  // loading from the first jump (init makes several trips before load():
  // without this the bar wouldn't appear until load is reached)
  loading.value = true
  try {
    const all = await api.get('/api/libraries')
    libs.value = (Array.isArray(all) ? all : []).filter((l) => l.kind === props.kind)
  } catch { libs.value = [] }
  try {
    pluginSources.value = (await loadPluginSources())
      .filter((p) => (p.kinds || [p.media]).includes(props.kind))
  } catch { pluginSources.value = [] }
  // the filter state rides the route query (F5 and pasted links paint the
  // same grid); sources that don't exist in this view validate away
  const f = validFilters(route.query)
  selLibs.value = f.libs
  selPlugs.value = f.plugins
  genresSel.value = f.genres
  favOnly.value = f.fav
  // the genres have to be waited for: without their title→id map the query's
  // filter doesn't resolve and the grid would come up empty (a race we hit
  // clicking a genre from a detail)
  await loadGenres()
  await loadFavorites()
  loadLibIndex()   // the badges go on top once the grid is painted
  await load()
}
onMounted(async () => {
  await init()
  await nextTick()
  io = new IntersectionObserver((entries) => {
    if (!entries[0].isIntersecting) return
    // the foot of the grid chains the next page of every source in play
    loadMore()
  }, { rootMargin: '600px 0px' })
  if (sentinel.value) io.observe(sentinel.value)
  // someone fixed the match from the detail: reload the grid
  window.addEventListener('vass:matched', load)
})
onUnmounted(() => {
  io?.disconnect()
  clearTimeout(deb)
  window.removeEventListener('vass:matched', load)
  toolbarMenu.value = null
})
</script>

<template>
  <div>
    <!-- search box + «Filtros» + chips of active filters -->
    <div class="d-flex align-center flex-wrap mb-4" style="gap: 12px">
      <v-text-field v-model="q" :placeholder="t(`${K}.searchPlaceholder`)"
                    variant="outlined" density="compact" hide-details
                    prepend-inner-icon="mdi-magnify" clearable
                    style="max-width: 340px" />
      <v-btn size="small" variant="tonal" :color="filtersOn ? 'primary' : undefined"
             :prepend-icon="showFilters ? 'mdi-tune' : 'mdi-tune-variant'"
             @click="showFilters = !showFilters">
        {{ t('browse.filters') }}
      </v-btn>
      <v-chip v-for="g in genresSel" :key="g" size="small" variant="tonal"
              closable @click:close="toggleGenre(g)">
        {{ glabel(g) }}
      </v-chip>
      <v-chip v-for="id in selLibs" :key="`lib-${id}`" size="small" variant="tonal"
              closable @click:close="toggleLib(id)">
        <template #prepend>
          <SourceIcon :source="libProv[id]" :name="libName(id)" :size="16" />
        </template>
        {{ libName(id) }}
      </v-chip>
      <v-chip v-for="id in selPlugs" :key="`plug-${id}`" size="small" variant="tonal"
              color="primary" closable @click:close="togglePlug(id)">
        <template #prepend>
          <SourceIcon source="plugin" :plugin-id="pluginFace(id).pluginId"
                      :name="pluginFace(id).name" :size="16" />
        </template>
        {{ pluginFace(id).name || id }}
      </v-chip>
      <v-chip v-if="favOnly" size="small" variant="tonal" color="error"
              prepend-icon="mdi-heart" closable @click:close="setFav(false)">
        {{ t(`${K}.favoritesOnly`) }}
      </v-chip>
    </div>

    <!-- the filter panel: invisible until the «Filtros» click (owner,
         19-dic). Source badges are cumulative like the TV guide's; genres
         are multi-select; favorites ride along. The state lives in the
         route query, so F5 and pasted links paint the same grid -->
    <v-expand-transition>
      <v-card v-show="showFilters" variant="tonal" class="pa-4 mb-4 filter-panel">
        <div class="filter-label mb-2">{{ t(`${K}.filterProvider`) }}</div>
        <div class="d-flex flex-wrap mb-4 provider-badges" style="gap: 8px">
          <v-chip v-for="l in libs" :key="l.id" size="small" color="primary"
                  :variant="selLibs.has(l.id) ? 'flat' : 'outlined'"
                  @click="toggleLib(l.id)">
            <SourceIcon :source="libProv[l.id]" :name="libName(l.id)" :size="14" class="me-1" />
            {{ l.title }}
          </v-chip>
          <v-chip v-for="p in pluginSources" :key="p.id" size="small" color="primary"
                  :variant="selPlugs.has(p.id) ? 'flat' : 'outlined'"
                  @click="togglePlug(p.id)">
            <SourceIcon source="plugin" :plugin-id="p.pluginId" :name="p.title" :size="14" class="me-1" />
            {{ p.title }}
          </v-chip>
        </div>
        <div class="filter-label mb-2">{{ t(`${K}.filterGenre`) }}</div>
        <div class="d-flex flex-wrap mb-1 genre-badges" style="gap: 8px">
          <!-- the same at-a-glance state as the TV guide's badges (owner,
               20-dic): picked = solid blue, free = outline — providers and
               genres wear one criterion, not two palettes -->
          <v-chip v-for="g in genreChoices" :key="g" size="small" color="primary"
                  :variant="genresSel.includes(g) ? 'flat' : 'outlined'"
                  @click="toggleGenre(g)">
            {{ glabel(g) }}
          </v-chip>
        </div>
        <v-checkbox :model-value="favOnly" hide-details density="compact"
                    :label="t(`${K}.favoritesOnly`)"
                    @update:model-value="setFav(!!$event)" />
      </v-card>
    </v-expand-transition>

    <v-progress-linear v-if="loading && !shown.length" indeterminate color="primary" />

    <!-- the round in the air: while the picked plugins are still fetching
         their shelves, the strip says who is being consulted (and covers
         the native reload too, whose only sign used to be a bar off-screen
         at the sentinel) — owner, 2-ene -->
    <div v-if="plugBusy || (loading && shown.length)"
         class="d-flex align-center pl-busy">
      <v-progress-linear indeterminate color="primary" class="pl-busy-bar" />
      <span class="text-caption text-medium-emphasis ms-3 text-truncate">
        {{ plugBusy ? t('browse.pluginsLoading', { names: plugNames })
                    : t('browse.refreshing') }}
      </span>
    </div>

    <!-- poster grid (thumbnails / compact view) -->
    <div v-else-if="shown.length && view !== 'list'"
         class="poster-grid" :class="{ compact: view === 'compact' }">
      <div v-for="it in shown" :key="keyOf(it)"
           class="poster-card" :class="{ 'is-selected': selected.has(keyOf(it)) }"
           @click="onCard(it)">
        <div class="poster-img">
          <ProviderBadge v-bind="it._plugin
                                 ? { provider: 'plugin', ...pluginFace(it._plugin) }
                                 : { provider: libProv[it.library_id] || 'other' }" />
          <v-icon v-if="inLib(it)" size="18" class="lib-badge"
                  :color="libBadge(it).color"
                  :title="t(libBadge(it).title)">mdi-check-circle</v-icon>
          <img v-if="it.thumb && !broken.has(keyOf(it))"
               :src="imgUrl(it.library_id, it.thumb)" loading="lazy" :alt="it.title"
               @error="broken.add(keyOf(it))" />
          <div v-else class="poster-fallback">
            <v-icon size="30">{{ isShow ? 'mdi-television-classic' : 'mdi-filmstrip' }}</v-icon>
          </div>
          <div v-if="selectMode" class="card-check"
               :class="{ on: selected.has(keyOf(it)) }">
            <v-icon size="18">
              {{ selected.has(keyOf(it)) ? 'mdi-check' : 'mdi-checkbox-blank-outline' }}
            </v-icon>
          </div>
          <!-- watched: seen = stamp; partial = progress bar -->
          <div v-if="cardSeen(it)" class="watch-check">
            <v-icon size="18" color="success" fill="currentColor">mdi-check-circle</v-icon>
          </div>
          <div v-else-if="cardPct(it)" class="watch-progress">
            <div :style="{ width: cardPct(it) + '%' }" />
          </div>
        </div>
        <div class="poster-title text-truncate">{{ it.title }}</div>
        <div class="poster-sub">
          <span>{{ it.year || '' }}</span>
          <span v-if="isShow && it.leafCount">
            {{ it.year ? ' · ' : '' }}{{ t(`${K}.episodesN`, { n: it.leafCount }) }}
          </span>
          <span v-else-if="!isShow && it.duration">
            {{ it.year ? ' · ' : '' }}{{ fmtDuration(it.duration) }}
          </span>
        </div>
        <div class="poster-acts">
          <v-btn v-if="!it._plugin" icon variant="text" size="x-small"
                 :color="favKeys.has(keyOf(it)) ? 'error' : undefined"
                 @click.stop="toggleFav(it)">
            <v-icon size="17">{{ favKeys.has(keyOf(it)) ? 'mdi-heart' : 'mdi-heart-outline' }}</v-icon>
          </v-btn>
        </div>
      </div>
    </div>

    <!-- list view -->
    <div v-else-if="shown.length" class="series-list">
      <div v-for="it in shown" :key="keyOf(it)"
           class="series-row" :class="{ 'is-selected': selected.has(keyOf(it)) }"
           @click="onCard(it)">
        <div class="row-thumb">
          <img v-if="it.thumb && !broken.has(keyOf(it))"
               :src="imgUrl(it.library_id, it.thumb)" loading="lazy" :alt="it.title"
               @error="broken.add(keyOf(it))" />
          <v-icon v-else size="20">{{ isShow ? 'mdi-television-classic' : 'mdi-filmstrip' }}</v-icon>
        </div>
        <div class="row-main">
          <div class="row-title text-truncate">{{ it.title }}</div>
          <div class="row-sub text-truncate">{{ subLine(it) }}</div>
        </div>
        <v-btn v-if="!it._plugin" icon variant="text" size="small"
               :color="favKeys.has(keyOf(it)) ? 'error' : undefined"
               @click.stop="toggleFav(it)">
          <v-icon size="18">{{ favKeys.has(keyOf(it)) ? 'mdi-heart' : 'mdi-heart-outline' }}</v-icon>
        </v-btn>
        <v-icon size="16" class="ms-1">mdi-chevron-right</v-icon>
      </div>
    </div>

    <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
      <template v-if="favOnly && !favorites.length">{{ t(`${K}.noFavorites`) }}</template>
      <template v-else-if="!libs.length && !pluginSources.length">
        {{ t(`${K}.emptyNoLibs`) }}
        <router-link to="/settings/sources" class="text-primary ms-1">
          {{ t('browse.goSources') }}
        </router-link>
      </template>
      <template v-else>{{ q.trim() ? t('browse.noResults') : t('browse.empty') }}</template>
    </div>

    <!-- infinite-scroll sentinel -->
    <div ref="sentinel" class="sentinel">
      <v-progress-linear v-if="loading && shown.length" indeterminate color="primary" />
    </div>

    <!-- the fallback only (no observer, or a failed page): the house scrolls
         by itself — «load more» is not the way (owner, 19-dic) -->
    <div v-if="plugFallback && !loading" class="text-center mt-4">
      <v-btn variant="tonal" color="primary" @click="retryPlugs">
        {{ t('browse.loadMore') }}
      </v-btn>
    </div>

    <!-- multiple-selection bar -->
    <div v-if="selectMode && selected.size" class="select-bar">
      <span class="text-body-2">{{ t(`${K}.selectedN`, { n: selected.size }) }}</span>
      <v-spacer />
      <v-btn size="small" variant="flat" color="primary" prepend-icon="mdi-heart"
             @click="favoriteSelected">
        {{ t(`${K}.favoriteSelected`) }}
      </v-btn>
      <v-btn size="small" variant="flat" prepend-icon="mdi-check-circle-outline"
             @click="watchSelected(true)">
        {{ t('play.markSeen') }}
      </v-btn>
      <v-btn size="small" variant="outlined" prepend-icon="mdi-eye-off-outline"
             @click="watchSelected(false)">
        {{ t('play.markUnseen') }}
      </v-btn>
      <v-btn size="small" variant="text" @click="selected = new Set">
        {{ t(`${K}.clearSelection`) }}
      </v-btn>
    </div>

    <!-- item detail (movies) -->
    <ItemDetailDialog :open="!!detail" :target="detail"
                      @update:open="detail = $event" />
    <PluginDetailDialog :open="!!pdetail" :item="pdetail?.item"
                        :provider="pdetail?.provider" :plugin-id="pdetail?.pluginId"
                        @update:open="pdetail = null" />
  </div>
</template>

<style scoped>
.poster-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(150px, 46vw), 1fr));
  gap: 18px 14px;
}
.poster-grid.compact {
  grid-template-columns: repeat(auto-fill, minmax(min(110px, 32vw), 1fr));
  gap: 14px 10px;
}
.poster-card { cursor: pointer; min-width: 0; }
.poster-card.is-selected .poster-img { outline: 2px solid #03a9f4; }
.lib-badge {
  position: absolute; top: 6px; right: 6px; z-index: 2;
  filter: drop-shadow(0 1px 3px rgba(0, 0, 0, 0.9));
}
.poster-img {
  position: relative;
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  transition: transform .15s, box-shadow .15s;
}
.poster-card:hover .poster-img { transform: translateY(-2px); box-shadow: 0 6px 18px #00000080; }
.poster-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.card-check {
  position: absolute; top: 6px; left: 6px;
  color: #fff; background: #000000a8; border-radius: 6px;
  padding: 3px; line-height: 1;
  border: 1px solid #ffffff70;
}
/* selected: solid blue box with a white check (blue on the poster was
   invisible: the problem we hit) */
.card-check.on { color: #fff; background: #03a9f4; border-color: #03a9f4; }
.poster-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.poster-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
.poster-acts { margin: 2px 0 0 -6px; }
.watch-check {
  position: absolute;
  top: 4px;
  right: 4px;
  background: #000000a0;
  border-radius: 50%;
  line-height: 0;
  padding: 2px;
}
.watch-progress {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 4px;
  background: #ffffff40;
}
.watch-progress > div {
  height: 100%;
  background: #03a9f4;
}
.series-list { display: flex; flex-direction: column; gap: 2px; }
.series-row {
  display: flex; align-items: center; gap: 14px;
  padding: 8px; border-radius: 8px; cursor: pointer;
}
.series-row:hover { background: #ffffff0f; }
.series-row.is-selected { background: #03a9f41f; }
.row-thumb {
  width: 40px; height: 60px; flex: none;
  border-radius: 4px; overflow: hidden;
  background: rgb(var(--v-theme-surface));
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.row-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.row-main { flex: 1; min-width: 0; }
.row-title { font-size: 14px; }
.row-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
.sentinel { height: 24px; margin-top: 12px; }
.pl-busy { margin: 10px 0 2px; }
.pl-busy-bar { width: 160px; flex: none; }
.filter-panel { border-radius: 10px; }
.filter-label { font-size: 12px; text-transform: uppercase; letter-spacing: .04em;
                color: rgba(var(--v-theme-on-surface), 0.55); }
.select-bar {
  position: fixed; left: 50%; transform: translate(-50%);
  bottom: 96px; z-index: 1600;
  display: flex; align-items: center; gap: 14px;
  background: rgb(var(--v-theme-surface)); border: 1px solid rgba(var(--v-theme-on-surface), 0.15); border-radius: 10px;
  padding: 8px 14px; box-shadow: 0 6px 24px #00000080;
}
</style>
