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
// tve_series in Series…): filtering by them switches the grid to browse()
const pluginSources = ref([])
const activePlugin = ref(null)   // provider id; null = native libraries
// The face of a plugin provider: the icon the plugin itself ships (resolved
// through the registry by plugin id; the puzzle is only the fallback). The
// view has the plugin id beside the provider id, so no badge has to guess.
function pluginFace(id) {
  const src = pluginSources.value.find((p) => p.id === id)
  return { pluginId: src?.pluginId || id || '', name: src?.title || '' }
}
const activeFace = computed(() => pluginFace(activePlugin.value))
const pdetail = ref(null)        // {item, provider, pluginId} plugin detail
const pMore = ref(false)         // the provider paginates and the page came full
const pFetched = ref(0)          // raw items received: the real offset
const pLoadingMore = ref(false)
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

// --- filters ---
const activeLib = ref(null)   // null = all providers
const genresSel = ref([])     // genre titles (Plex's id varies per library)
const favOnly = ref(false)
const genresByLib = ref({})   // libId -> [{key, title}]
const favorites = ref([])
const favKeys = computed(() => new Set(favorites.value.map((f) => f.item_key)))

const targetLibs = computed(() =>
  activeLib.value ? libs.value.filter((l) => l.id === activeLib.value) : libs.value)

const genreUnion = computed(() => {
  const s = new Set()
  for (const l of libs.value)
    for (const g of genresByLib.value[l.id] || []) s.add(g.title)
  return [...s].sort((a, b) => a.localeCompare(b))
})
// Plex ids of the genres chosen in that library; null if the library misses
// any: with AND semantics no item of it could satisfy them
function genreKeysFor(libId) {
  if (!genresSel.value.length) return []
  const list = genresByLib.value[libId] || []
  const keys = genresSel.value
    .map((g) => list.find((x) => x.title === g)?.key).filter((k) => k !== undefined)
  return keys.length === genresSel.value.length ? keys : null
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
    .filter((it) => !activeLib.value || it.library_id === activeLib.value)
    .filter((it) => !needle || (it.title || '').toLowerCase().includes(needle))
    .sort((a, b) => (a.title || '').localeCompare(b.title || ''))
})

const shown = computed(() => (favOnly.value ? favList.value : items.value))
const hasMore = computed(() =>
  !favOnly.value && !activePlugin.value && !q.value.trim() && items.value.length < total.value)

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
  const reqs = targetLibs.value.map(async (l) => {
    const gks = genreKeysFor(l.id)
    if (gks === null) return { items: [], total: 0 }
    const d = await api.get(`/api/libraries/${l.id}/items`,
      { start: from, size: PAGE, sort: plexSort.value, genre: gks.join(','),
        lang: locale.value })
    for (const it of d.items) it.library_id = l.id
    return { items: d.items, total: d.total }
  })
  // allSettled: one library down (source just deleted, NAS unmounted…)
  // must not empty the grid of the others
  const res = await Promise.allSettled(reqs)
  const ok = res.filter((r) => r.status === 'fulfilled').map((r) => r.value)
  return {
    items: ok.flatMap((r) => r.items),
    total: ok.reduce((s, r) => s + r.total, 0),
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
  try {
    if (activePlugin.value) {
      // plugin provider: the grid is its browse(), with the search box
      // re-querying the provider (it filters better than us going blind)
      const d = await api.get(
        `/api/plugins/browse/${encodeURIComponent(activePlugin.value)}`,
        { q: q.value.trim(), limit: 100, offset: 0 })
      items.value = (d.items || []).map((it) => ({
        ...it, _plugin: activePlugin.value,
        thumb: it.poster, duration: it.duration_ms || 0,
      }))
      pFetched.value = (d.items || []).length
      pMore.value = !!d.more
      total.value = items.value.length
    } else if (favOnly.value) {
      items.value = []
      total.value = favList.value.length
    } else if (q.value.trim()) {
      const d = await api.get('/api/search', { q: q.value.trim() })
      let out = d.items.filter((i) => i.kind === props.kind)
      if (activeLib.value) out = out.filter((i) => i.library_id === activeLib.value)
      if (genresSel.value.length)
        out = out.filter((i) => genresSel.value.every((g) => (i.genre || []).includes(g)))
      items.value = sortItems(out)
      total.value = items.value.length
    } else {
      const d = await fetchPage(0)
      items.value = sortItems(d.items)
      total.value = d.total
      prefetchRest(gen)      // the rest goes in the background, without waiting for the scroll
    }
  } catch {
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

// "load more" of the plugin grid: next page of browse() (the backend says
// `more` only if the provider really paginates). It doesn't use native
// infinite scroll: here the total is unknown and the provider rules.
async function loadMorePlugin() {
  if (pLoadingMore.value || loading.value || !activePlugin.value) return
  pLoadingMore.value = true
  try {
    const d = await api.get(
      `/api/plugins/browse/${encodeURIComponent(activePlugin.value)}`,
      { q: q.value.trim(), limit: 100, offset: pFetched.value })
    const have = new Set(items.value.map((it) => it.ref))
    const fresh = (d.items || []).filter((it) => !have.has(it.ref))
      .map((it) => ({ ...it, _plugin: activePlugin.value,
                      thumb: it.poster, duration: it.duration_ms || 0 }))
    pFetched.value += (d.items || []).length
    items.value = [...items.value, ...fresh]
    pMore.value = !!d.more
    total.value = items.value.length
  } catch { /* the current grid stays as-is */ }
  finally { pLoadingMore.value = false }
}

async function loadMore() {
  if (loading.value || !hasMore.value) return
  const gen = loadGen
  loading.value = true
  try {
    start += PAGE
    const d = await fetchPage(start)
    if (gen !== loadGen) return        // load() restarted the grid: out
    // the server may have added/removed dedups between pages (the window
    // shifts): filter out what we already have
    const have = new Set(items.value.map(keyOf))
    items.value = sortItems([...items.value,
                             ...d.items.filter((it) => !have.has(keyOf(it)))])
    total.value = d.total
  } catch {
    if (gen === loadGen) start -= PAGE
  } finally {
    if (gen === loadGen) loading.value = false
  }
}

// --- background prefetch: with the first page on screen we keep asking for
//     pages on our own, without waiting for the user to reach the end; at the
//     end the whole library is in the grid (and in the server's cache) ---
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
async function prefetchRest(gen) {
  let fails = 0
  while (gen === loadGen && hasMore.value) {
    await sleep(350)                   // breathe between pages: don't hammer
    if (gen !== loadGen || !hasMore.value) return
    if (loading.value) continue        // the sentinel is ahead: wait
    const before = items.value.length
    await loadMore()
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
  const query = {}
  if (activePlugin.value) query.plugin = activePlugin.value
  else if (activeLib.value) query.lib = String(activeLib.value)
  if (genresSel.value.length) query.genre = genresSel.value.join(',')
  if (favOnly.value && !activePlugin.value) query.fav = '1'
  router.replace({ query })
}
function setLib(id) { activeLib.value = id; activePlugin.value = null; syncQuery(); load() }
function setPlugin(id) {
  activePlugin.value = id
  activeLib.value = null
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

// --- toolbar menu (the three dots, like on MA) ---
const menuItems = computed(() => [
  { icon: 'mdi-format-list-checkbox', label: t(`${K.value}.selectMultiple`),
    checked: selectMode.value, onClick: toggleSelectMode },
  { icon: 'mdi-filter-variant-outline', label: t(`${K.value}.filterGenre`), children: [
    { label: t(`${K.value}.allGenres`), checked: !genresSel.value.length,
      onClick: () => setGenres([]) },
    ...genreUnion.value.map((g) => ({
      label: g, checked: genresSel.value.includes(g), onClick: () => toggleGenre(g) })),
  ] },
  { icon: 'mdi-heart-outline', label: t(`${K.value}.favoritesOnly`),
    checked: favOnly.value, onClick: () => setFav(!favOnly.value) },
  { icon: 'mdi-database-outline', label: t(`${K.value}.filterProvider`), children: [
    { label: t(`${K.value}.allProviders`),
      checked: !activeLib.value && !activePlugin.value,
      onClick: () => setLib(null) },
    ...libs.value.map((l) => ({
      label: libName(l.id), checked: activeLib.value === l.id,
      onClick: () => setLib(l.id) })),
    ...pluginSources.value.map((p) => ({
      label: `${p.title} · ${p.plugin}`, checked: activePlugin.value === p.id,
      onClick: () => setPlugin(p.id) })),
  ] },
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

// debounced search box
let deb = null
watch(q, () => { clearTimeout(deb); deb = setTimeout(load, 400) })

// query → state: if only our route's query changes (genre chip from the
// dialog, browser back button), Vue reuses the component and onMounted/init
// don't run again: the filters have to be re-applied by hand. Same when
// jumping between /series and /movies: sharing a component, the router
// reuses the instance, and with a new kind the whole catalog has to restart
// (libraries, genres, favorites, view preferences).
const sameList = (a, b) => a.length === b.length && a.every((x) => b.includes(x))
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
  const qLib = Number(route.query.lib)
  const lib = qLib && libs.value.some((l) => l.id === qLib) ? qLib : null
  const plug = String(route.query.plugin || '') || null
  const genres = String(route.query.genre || '').split(',').filter(Boolean)
  const fav = route.query.fav === '1'
  if (plug === activePlugin.value && lib === activeLib.value
      && sameList(genres, genresSel.value) && fav === favOnly.value)
    return // the one changing the query is us (syncQuery): nothing to do
  activePlugin.value = plug
  activeLib.value = plug ? null : lib
  genresSel.value = genres
  favOnly.value = fav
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
  const qPlug = String(route.query.plugin || '') || null
  activePlugin.value = qPlug && pluginSources.value.some((p) => p.id === qPlug)
    ? qPlug : null
  const qLib = Number(route.query.lib)
  activeLib.value = !activePlugin.value && qLib && libs.value.some((l) => l.id === qLib)
    ? qLib : null
  genresSel.value = String(route.query.genre || '').split(',').filter(Boolean)
  favOnly.value = route.query.fav === '1'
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
    if (entries[0].isIntersecting) loadMore()
  })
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
    <!-- search box + chips of active filters -->
    <div class="d-flex align-center flex-wrap mb-4" style="gap: 12px">
      <v-text-field v-model="q" :placeholder="t(`${K}.searchPlaceholder`)"
                    variant="outlined" density="compact" hide-details
                    prepend-inner-icon="mdi-magnify" clearable
                    style="max-width: 340px" />
      <v-chip v-for="g in genresSel" :key="g" size="small" variant="tonal"
              closable @click:close="toggleGenre(g)">
        {{ g }}
      </v-chip>
      <v-chip v-if="activeLib" size="small" variant="tonal" closable
              @click:close="setLib(null)">
        {{ libName(activeLib) }}
      </v-chip>
      <v-chip v-if="activePlugin" size="small" variant="tonal" color="primary" closable
              @click:close="setLib(null)">
        <template #prepend>
          <SourceIcon source="plugin" :plugin-id="activeFace.pluginId"
                      :name="activeFace.name" :size="16" />
        </template>
        {{ activeFace.name || activePlugin }}
      </v-chip>
      <v-chip v-if="favOnly" size="small" variant="tonal" color="error"
              prepend-icon="mdi-heart" closable @click:close="setFav(false)">
        {{ t(`${K}.favoritesOnly`) }}
      </v-chip>
    </div>

    <v-progress-linear v-if="loading && !shown.length" indeterminate color="primary" />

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

    <!-- "load more" of the plugin grid (browse paginated by offset) -->
    <div v-if="activePlugin && pMore && !loading" class="text-center mt-4">
      <v-btn variant="tonal" color="primary" :loading="pLoadingMore"
             @click="loadMorePlugin">{{ t('browse.loadMore') }}</v-btn>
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
.select-bar {
  position: fixed; left: 50%; transform: translate(-50%);
  bottom: 96px; z-index: 1600;
  display: flex; align-items: center; gap: 14px;
  background: rgb(var(--v-theme-surface)); border: 1px solid rgba(var(--v-theme-on-surface), 0.15); border-radius: 10px;
  padding: 8px 14px; box-shadow: 0 6px 24px #00000080;
}
</style>
