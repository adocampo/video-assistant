<script setup>
// Plugin item detail: a thin container over DetailShell — the same template
// as the Plex/Dispatcharr/file detail pages, without a style clone. The
// provider's detail() already brings the standard shape (title/year/synopsis/
// cast 'A | B'/audio[]/subtitles[]/episodes[]…): here it is normalized and
// little more. TMDB finishes the job (enrich endpoint): with IMDb on the
// detail it's the anchor, and a card that ships no external id at all
// (va-pluto's detail, say) is resolved by title + year — the core dresses
// every card: backdrop, cast with photos, related titles, exactly like a
// Plex one, and the plugin never has to know. A card whose episodes carry
// season markers wears the series shape (season rows that expand into
// their episodes, the source's own per-season pagination behind them); a
// channel or a flat program keeps the 16:9 grid. Favorite and watched
// are stored right here, in the core tables, keyed plugin:{provider}:{ref}.
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'
import { fmtDuration } from '../lib/plex'
import { playPluginItem } from '../lib/players'
import { channelMeta, compactCount } from '../lib/channel'
import { crumbs } from '../lib/toolbar'
import { whereFor, whereOpen, wherePkgKey, whereMine } from '../lib/where'
import { recOpen, recMarks } from '../lib/recroute'
import { tileFrom } from '../lib/tiles'
import { cacheKey, channelCache } from '../lib/channelcache'
import { fichaQuery, channelLinkOf, mediaRowsOf, resumeStartOf } from '../lib/pluginficha'
import { isSeasonCard, seasonNumbers, seasonPage, episodesOfSeason, epRowFrom,
         enrichKindOf, tmdbSeasonPlan, groupFlatBySeasons, singleSeasonOf } from '../lib/seasons'
import { canUnsubscribe, unsubscribeChannel, unsubMessage,
         invalidateSections, announceUnsubscribed } from '../lib/unsub'
import { canMutate, mutateSectionItem, mutateMessage, houseIcon,
         mutationTakesRowOut, invalidateSection, announceMutated } from '../lib/mutate'
import { pluginNames } from '../lib/plugins'
import { qualityChoices, savedQuality } from '../lib/quality'
import { seenFor, markSeen, markUnseen, loadWatch,
         playPrefs, loadPrefs, prefsReady, savePrefs } from '../lib/watch'
import DetailShell from './DetailShell.vue'
import PlayButton from './PlayButton.vue'
import BrandIcon from './BrandIcon.vue'

const props = defineProps({
  open: Boolean,
  page: Boolean,                            // page mode (plugin-ficha route)
  item: { type: Object, default: null },    // the browse/search item
  refStr: { type: String, default: '' },    // ref to open without an item
  provider: { type: String, default: '' },
  pluginId: { type: String, default: '' },
  // the apartado this item was opened from and the row actions it declares:
  // the ficha wears the same actions the tile wears (owner, 19-dic — «añadir
  // a Ver más tarde» and «me gusta» belong on the card, not only on the grid)
  section: { type: String, default: '' },
  mutations: { type: Array, default: () => [] },
})
const emit = defineEmits(['update:open'])
const { t, locale } = useI18n()
const router = useRouter()

const full = ref(null)        // the provider's detail() (if any)
const enrich = ref(null)      // what TMDB adds via IMDb (ratings, photos…)
const favorites = ref([])
const loading = ref(false)
const audio = ref('')         // audio track index ("", "0", "1"…
const subs = ref('')          // subtitle index ('' = none)
const quality = ref('')       // resolution height ('' = the plugin's floor)
const busy = ref(false)
const epShown = ref(60)       // episode list pagination
const extraEps = ref([])      // pages 2+ of a paging card, accumulated
const epPages = ref(0)        // pages of the card already accumulated
const epLoading = ref(false)  // a page is on its way
const serverMore = ref(false) // the card announced episodes_more
const epFailed = ref(false)   // a page failed: the auto-loader stops, retry by hand

// «Dejar de seguir»: only for a channel card (ch: ref) of a plugin that
// serves the endpoint. Destructive — it mutates the owner's real account —
// so a click never suffices: the button opens an explicit confirmation.
const unsubOk = ref(false)
const unsubAsk = ref(false)
const unsubBusy = ref(false)
const isChannel = computed(() => refStr.value.startsWith('ch:'))
const canUnsub = computed(() => unsubOk.value && isChannel.value)
watch(() => props.pluginId, async (id) => {
  unsubOk.value = await canUnsubscribe(id).catch(() => false)
}, { immediate: true })

// the row actions the apartado declared, worn by the card: they only exist
// when the card knows its apartado AND the plugin proved the mutate endpoint
// (the core already stripped the promise if the route isn't there). The house
// paints the icon and decides who takes the row out — same reading as on the
// tile (lib/mutate).
const mutateOk = ref(false)
const mutAsk = ref(null)     // { action, label, confirm, removes } while open
const mutBusy = ref(false)
watch(() => props.pluginId, async (id) => {
  mutateOk.value = await canMutate(id).catch(() => false)
}, { immediate: true })
const declared = computed(() => (props.section && mutateOk.value ? props.mutations : [])
  .filter((m) => m && m.action)
  .map((m) => ({ ...m, icon: houseIcon(m), removes: mutationTakesRowOut(m) })))

const LANGS = { es: 'Spanish', ca: 'Catalan', gl: 'Galician', eu: 'Basque',
                en: 'English', fr: 'French', qaa: 'Original', qav: 'Original' }
const langName = (l) => LANGS[(l || '').toLowerCase()] || (l || '').toUpperCase()

const d = computed(() => ({ ...(props.item || {}), ...(full.value || {}) }))
const refStr = computed(() => props.refStr || props.item?.ref || '')
// the channel declaration (channel_meta in the detail): it decorates the
// hero and turns the episode list into the YouTube-style grid. Absent, the
// card is a plain one — the core never guesses a channel from the data
const cmeta = computed(() => channelMeta(full.value))
// the channel the video belongs to: with a channel_ref announced (the
// contract), its name is a door to the channel's card; without one the
// name stays plain text — never a link that goes nowhere. A channel card
// never links to itself.
const channelLink = computed(() => (cmeta.value ? null : channelLinkOf(d.value)))
// the plugin's display name for the media block («Fuente: YouTube»)
const pluginName = ref('')
watch(() => props.pluginId, async (id) => {
  pluginName.value = ''
  if (id) pluginName.value = (await pluginNames())[id] || ''
}, { immediate: true })
const cast = computed(() => {
  // with a TMDB match, TMDB's cast: it brings photos for the CastRow
  if (enrich.value?.cast?.length) return enrich.value.cast.slice(0, 12)
  const c = d.value.cast
  // plugins usually bring the cast as a list… or as a loose string
  // (RTVE separates it by " | ", others by commas: any of them works)
  const list = Array.isArray(c) ? c : (typeof c === 'string' ? c.split(/[|,]/) : [])
  return list.map((x) => (typeof x === 'string' ? { name: x.trim() }
                                               : { name: (x?.name || '').trim() }))
    .filter((x) => x.name).slice(0, 12)
})
const genres = computed(() => [...new Set((d.value.genres || []).filter(Boolean))])
const metaLine = computed(() => {
  // a channel names itself with its handle and its counts
  if (cmeta.value) {
    const m = cmeta.value
    return [
      m.handle,
      m.subscribers ? t('channel.subsN', { n: compactCount(m.subscribers, locale.value) }) : '',
      m.videos ? t('channel.videosN', { n: compactCount(m.videos, locale.value) }) : '',
    ].filter(Boolean).join(' · ')
  }
  return [
    d.value.year,
    d.value.duration_ms ? fmtDuration(d.value.duration_ms) : '',
    // the channel (or program) names the card for items without a year or a
    // synopsis — a YouTube live or an RTVE channel row says where it airs.
    // With a clickable channel the name rides the link, not the plain line.
    channelLink.value
      ? (d.value.program && !d.value.channel ? d.value.program : '')
      : (d.value.channel || d.value.program),
    d.value.program_type,
    d.value.seasons > 1 ? t('pluginFicha.seasons', { n: d.value.seasons }) : '',
  ].filter(Boolean).join(' · ')
})
const titleChips = computed(() => {
  const out = []
  if (seenNow.value)
    out.push({ icon: 'mdi-check-circle', color: 'success', label: t('watch.watched') })
  if (d.value.geographic_restriction)
    out.push({ icon: 'mdi-map-marker-alert', color: 'warning', label: t('pluginFicha.geo') })
  return out
})
const imdbUrl = computed(() => {
  const id = String(d.value.imdb || '')
  return id ? `https://www.imdb.com/title/${id.startsWith('tt') ? id : `tt${id}`}/` : ''
})
const audioItems = computed(() => (full.value?.audio || []).map((a, i) => ({
  title: a.name || langName(a.language), value: String(i),
})))
const subItems = computed(() => [
  { title: t('play.noSubs'), value: '' },
  ...(full.value?.subtitles || []).map((s, i) => ({
    title: s.name || langName(s.language), value: String(i),
  })),
])
// the resolution ladder the resolve announced (grafted onto the detail by
// the core): no announcement, no selector — the plugin's own floor stands
const qualityItems = computed(() => qualityChoices(full.value?.qualities))
// «Detalles del archivo», filled with what the plugin really announced
// (source, duration, ladder, tracks, director) — nothing announced, nothing
// shown: the header hides itself instead of framing an empty section
const mediaRows = computed(() => mediaRowsOf(d.value, { providerName: pluginName.value }))
// the card's episodes plus every page the «load more» has accumulated, on
// the one tile every plugin grid wears: upload_date paints as «hace 5 días»
// and view_count as «12 mil vistas» where the plugin announces them — a row
// without either paints neither, nothing is invented
const episodes = computed(() => [...(full.value?.episodes || []), ...extraEps.value]
  .map((e) => tileFrom(e, {
    locale: locale.value, dayBefore: t('channel.dayBefore'),
    viewsLabel: (n) => t('channel.viewsN', { n }),
  })))
// the server page promise: a grid has no client cap for a channel (the pages
// are the pagination, the sentinel walks them), so its sentinel stands while
// the card promises pages; a card that answered everything at once (a va-tve
// program) is walked by the client-side «mostrar más» instead
const epMore = computed(() => serverMore.value
  && epShown.value >= episodes.value.length)

// --- the series shape: season rows that expand into their episodes -------
// The contract didn't change (episodes[] + episodes_more): the house read
// the season markers and dresses the list as seasons. The source pages BY
// season (va-pluto: detail(ref, page) answers the page-th season and says
// which one it is), so expanding a season asks for its page once and banks
// it; the first season already arrived with the card.
// And when the source ships everything flat but the enrichment matched the
// card to a real multi-season series (La Promesa at RTVE), the house cuts
// the seasons itself with the TMDB plan: rows expand client-side, no page
// to ask for because the card already answered everything.
const seasonNums = computed(() => seasonNumbers(full.value))
const tmdbPlan = computed(() => tmdbSeasonPlan(full.value, enrich.value))
// the one-template rule (owner, 20-dic): a flat card TMDB doesn't know
// (Orilla Sur) doesn't get the old flat dump — its episodes ride one
// «Única temporada» row that expands like any other
const singleSeason = computed(() => singleSeasonOf(d.value, enrich.value))
const seriesShape = computed(() => seasonCard.value || tmdbPlan.value.length > 0
  || singleSeason.value)
// the card's raw episodes (the season rows normalize them themselves)
const rawEps = computed(() => [...(full.value?.episodes || []), ...extraEps.value])
const seasonOpen = ref(new Set())
const seasonEps = ref({})     // season number → the episodes of its page
const seasonBusy = ref(0)     // the season whose page is on its way
// the covers' fallback (owner, 20-dic): a season without its own poster
// wears the series' art — poster first, backdrop after; the icon is only
// the last resort of a card with no art at all
const seriesArt = computed(() => d.value.poster || enrich.value?.poster
  || d.value.backdrop || enrich.value?.backdrop || '')
const seasonRows = computed(() => seasonCard.value
  ? seasonNums.value.map((n) => ({
      key: `s${n}`, n, open: seasonOpen.value.has(n),
      title: t('series.seasonN', { n }),
    }))
  : tmdbPlan.value.length
    ? tmdbPlan.value.map((s) => ({
        key: `s${s.n}`, n: s.n, open: seasonOpen.value.has(s.n),
        title: s.title || t('series.seasonN', { n: s.n }),
        sub: t('series.episodesN', { n: s.count }),
        poster: s.poster,
      }))
    : singleSeason.value
      ? [{ key: 's1', n: 1, open: seasonOpen.value.has(1),
           title: t('series.singleSeason'),
           sub: t('series.episodesN', { n: rawEps.value.length }) }]
      : [])
const seasonEpsOf = computed(() => {
  if (singleSeason.value)
    return { s1: rawEps.value
      .slice(0, epShown.value || rawEps.value.length).map(epRowFrom) }
  if (!seasonCard.value && tmdbPlan.value.length) {
    const out = {}
    const grouped = groupFlatBySeasons(full.value?.episodes, tmdbPlan.value)
    for (const [n, eps] of Object.entries(grouped))
      out[`s${n}`] = eps.map(epRowFrom)
    return out
  }
  const pool = [...(full.value?.episodes || []),
                ...Object.values(seasonEps.value).flat()]
  const out = {}
  for (const s of seasonRows.value)
    out[s.key] = episodesOfSeason(pool, s.n).map(epRowFrom)
  return out
})
// the single season walked client-side (a program that answered everything
// at once) or by the card's own pages when it still promises more
const singleMore = computed(() => singleSeason.value
  && (serverMore.value || epShown.value < rawEps.value.length))
function showMoreEps() {
  if (serverMore.value) loadPage()
  else epShown.value += 60
}
async function toggleSeason(s) {
  const open = new Set(seasonOpen.value)
  if (open.has(s.n)) {
    open.delete(s.n)
    seasonOpen.value = open
    return
  }
  open.add(s.n)
  seasonOpen.value = open
  if (!seasonCard.value) return        // the TMDB plan is all local already
  if (seasonEps.value[s.n] || !props.pluginId) return
  const idx = seasonPage(seasonNums.value, s.n)
  if (idx <= 0) return        // page 0 came with the card; unknown: nothing to ask
  seasonBusy.value = s.n
  try {
    const more = await api.get(`/api/plugins/${props.pluginId}/detail`,
      { provider: props.provider, ref: refStr.value, page: idx })
    seasonEps.value = { ...seasonEps.value, [s.n]: more?.episodes || [] }
    storeCard()
  } catch { /* the row stays honest: the next click tries again */ }
  finally { seasonBusy.value = 0 }
}

// --- what TMDB finishes: ratings, cast with photos, backdrop, recs ------
// IMDb is the anchor when the source publishes one. A card that ships no
// external id at all (va-pluto's detail, say) is resolved by title + year
// against TMDB — the core's job, the plugin never learns it exists. A
// channel card and a live stream don't get dressed up: their subject is
// the channel or the broadcast, not a title with a card of its own.
const imdbId = computed(() => String(full.value?.imdb || props.item?.imdb || ''))
const seasonCard = computed(() => isSeasonCard(full.value))
// the shelf the card belongs to: markers, a declared season count or a
// «series» program type all search TMDB as TV — a flat La Promesa with 6
// seasons is a series, not the short film that shares its name (20-dic)
const enrichKind = computed(() => enrichKindOf(d.value))
const enrichKey = computed(() => [
  imdbId.value, d.value.title || '', d.value.year || '',
  enrichKind.value, cmeta.value ? 'chan' : '', d.value.live ? 'live' : '',
].join('|'))
let enrichGen = 0
const enrichPending = ref(false)
watch(enrichKey, async () => {
  const gen = ++enrichGen
  enrich.value = null
  if (cmeta.value || d.value.live) { enrichPending.value = false; return }
  enrichPending.value = true
  const lang = locale.value
  const id = imdbId.value
  const r = id
    ? await api.get('/api/tmdb/enrich', { imdb: id, lang }).catch(() => null)
    : (d.value.title
        ? await api.get('/api/tmdb/enrich', {
            title: String(d.value.title), year: String(d.value.year || ''),
            kind: enrichKind.value, lang }).catch(() => null)
        : null)
  if (gen !== enrichGen) return    // the user moved on: this answer is stale
  enrich.value = r && r.tmdb_id ? r : null
  enrichPending.value = false
}, { immediate: true })
const ratingChips = computed(() => {
  const e = enrich.value
  if (!e?.tmdb_id) return []
  const out = []
  if (e.rating)
    out.push({ brand: 'tmdb', label: 'TMDB',
               href: `https://www.themoviedb.org/${e.kind}/${e.tmdb_id}`,
               score: Number(e.rating).toFixed(1),
               sub: e.vote_count ? t('tmdbd.votesN', { n: e.vote_count }) : '' })
  const r = e.ratings || {}
  if (r.imdb)
    out.push({ brand: 'imdb', label: 'IMDb',
               href: e.imdb_id ? `https://www.imdb.com/title/${e.imdb_id}/` : '',
               score: r.imdb.score, sub: r.imdb.votes })
  if (r.rt)
    out.push({ brand: 'rt', label: 'Rotten Tomatoes', href: r.rt.url || '',
               score: r.rt.score, sub: '' })
  return out
})
const recs = computed(() => enrich.value?.recommendations || [])
// the similar grid wears the same marks as every rec grid (the owner, 27-dic:
// a card you own must say so and open your copy, not the TMDB detour): green
// band for the library copy, cyan frame + chip for a service of the house
const recsIn = ref({})
const recsWhere = ref({})
const recKind = computed(() => enrich.value?.kind || 'movie')
const recRows = computed(() => recs.value.map((r) => {
  const own = recsIn.value[`${recKind.value}:${r.tmdb_id}`]
  return { ...r, owned: !!own,
           ...recMarks(own, recsWhere.value[`${recKind.value}:${r.tmdb_id}`]) }
}))
async function openRec(r) {
  const kind = recKind.value
  const own = recsIn.value[`${kind}:${r.tmdb_id}`]
  if (await recOpen({ kind, tmdb_id: r.tmdb_id, title: r.title, year: r.year },
                    own, recsWhere.value[`${kind}:${r.tmdb_id}`], router))
    return
  router.push(`/tmdb/${kind}/${r.tmdb_id}`)
}
watch(recs, async (list) => {
  recsIn.value = {}
  recsWhere.value = {}
  if (!list.length) return
  const kind = recKind.value
  const ids = list.map((r) => r.tmdb_id).join(',')
  api.get('/api/inlibrary', kind === 'tv' ? { tv: ids } : { movie: ids })
    .then((m) => { recsIn.value = m || {} }).catch(() => {})
  whereMine(list.map((r) => ({ kind, tmdb_id: r.tmdb_id })))
    .then((w) => { recsWhere.value = w }).catch(() => {})
}, { immediate: true })

// --- «Otras formas de ver» en la ficha del plugin (el dueño, 27-dic): la
// tarjeta conoce su id TMDB gracias al enrich, así que puede fusionarse con
// el resto de la casa. Si tienes copia en tu biblioteca, eso es lo primero:
// reproducir lo tuyo no gasta un slot del servicio. Los demás servicios con
// plugin saltan de un clic; el servicio actual no se repite (ya estamos en
// su casa) y no hay logos de servicios que no podemos reproducir.
const where = ref([])
const whereLib = ref(null)
const whereBusy = ref(false)
const whereOthers = computed(() => where.value.filter((s) =>
  (s.va || []).length && !(s.va || []).some((v) => v.provider === props.provider)))
const whereAny = computed(() => !!whereLib.value?.library_id || whereOthers.value.length > 0)
watch(() => [enrich.value?.tmdb_id, enrich.value?.kind], async ([id, k]) => {
  where.value = []
  whereLib.value = null
  if (!id) return
  const kind = k || 'movie'
  whereFor(kind, id).then((svcs) => {
    if (enrich.value?.tmdb_id === id) where.value = svcs
  })
  try {
    const m = await api.get('/api/inlibrary',
      kind === 'tv' ? { tv: String(id) } : { movie: String(id) })
    if (enrich.value?.tmdb_id === id) whereLib.value = m?.[`${kind}:${id}`] || null
  } catch { /* sin respuesta de biblioteca: la banda, si hay, solo con servicios */ }
}, { immediate: true })
function goWhereLib() {
  const l = whereLib.value
  if (!l?.library_id) return
  router.push(enrich.value?.kind === 'tv'
    ? `/series/${l.library_id}/${l.ratingKey}`
    : `/movie/${l.library_id}/${l.ratingKey}`)
}
async function openWhere(s) {
  const e = enrich.value
  if (!e?.tmdb_id) return
  whereBusy.value = true
  try {
    const r = await whereOpen(e.kind || 'movie', e.tmdb_id, s.provider_id,
                              e.title || d.value.title, e.year || d.value.year)
    const f = r?.found
    if (f) {
      const q = { ref: f.ref, title: f.title }
      if (f.poster) q.poster = f.poster
      router.push({ path: `/plugin-ficha/${f.plugin_id}/${f.provider}`, query: q })
      return
    }
    window.dispatchEvent(new CustomEvent('vass:toast', { detail: t('where.gone', {
      title: e.title || d.value.title || '', service: s.name || s.provider_id,
    }) }))
  } finally { whereBusy.value = false }
}

// --- trailer in the hero: whenever TMDB matches the card (by IMDb or by
// title+year), its trailer plays in the hero for ANY source — Pluto, Runtime
// and RTVE dress theirs exactly like a Plex one (owner, 20-dic). Channel
// cards and live streams have no trailer to play; no match, no button.
// Since 28-dic the trailer rides BOTH faces of the card (page and dialog):
// the dialog wears it above the cast, the same template for every source.
const trailer = ref(null)
let trailerGen = 0
const trailerFor = computed(() => {
  if (cmeta.value || d.value.live) return ''    // channels and live: no trailer
  const e = enrich.value
  return e?.tmdb_id ? `${e.kind || 'movie'}:${e.tmdb_id}` : ''
})
watch(trailerFor, async (k) => {
  const gen = ++trailerGen
  trailer.value = null
  if (!k) return
  const [kind, id] = k.split(':')
  const r = await api.get(`/api/tmdb/${kind}/${id}/trailer`,
                          { lang: locale.value }).catch(() => null)
  if (gen !== trailerGen) return
  trailer.value = r?.yt ? { key: r.yt, name: r.name || '' } : null
}, { immediate: true })

// the theme song rides with the enrichment (mode "theme"): the core probed
// iTunes with the matched title and answers {} when nothing trustworthy
// matched — the hero then behaves as its base mode
const themeSong = computed(() => {
  const s = enrich.value?.theme_song
  return s?.url ? { url: s.url, title: s.title || '', artist: s.artist || '' } : null
})

// --- the toolbar breadcrumb (page mode): the ficha lives on a shelf -------
// «Series → La Promesa», not «Navegar»: the route title says where the
// link came from, the crumb says where the card is. The kind is the card's
// own signal when it has one (seasons, markers, program type) and TMDB's
// verdict once it matches; a channel or a live stream has no shelf and
// keeps the route's title. Same discipline as the other views: I only
// clear what is still mine, and late answers never write after unmount.
const shelfKind = computed(() => {
  if (!props.page || cmeta.value || d.value.live) return ''
  if (enrichKindOf(d.value) === 'tv') return 'tv'
  if (!enrich.value?.tmdb_id) return ''
  return enrich.value.kind === 'tv' ? 'tv' : 'movie'
})
let myCrumbs = []
watch(() => [shelfKind.value, String(d.value.title || '')], ([k, title]) => {
  if (crumbs.value === myCrumbs) crumbs.value = []
  myCrumbs = []
  if (!k || !title) return
  myCrumbs = [{ title: t(k === 'tv' ? 'nav.shows' : 'nav.movies'),
                to: k === 'tv' ? '/series' : '/movies' },
              { title }]
  crumbs.value = myCrumbs
}, { immediate: true })
onUnmounted(() => {
  if (crumbs.value === myCrumbs) crumbs.value = []
})

// --- local favorite and watched (core KV by provider+ref) ---
const itemKey = computed(() => (props.provider && refStr.value)
  ? `plugin:${props.provider}:${refStr.value}` : '')
const isFav = computed(() => favorites.value.some((x) => x.item_key === itemKey.value))
const seenNow = computed(() => seenFor(itemKey.value))
onMounted(async () => {
  loadWatch().catch(() => {})
  favorites.value = await api.get('/api/favorites').catch(() => [])
})
async function toggleFav() {
  if (!itemKey.value) return
  if (isFav.value) {
    await api.delete(`/api/favorites?item_key=${encodeURIComponent(itemKey.value)}`)
      .catch(() => {})
    favorites.value = favorites.value.filter((x) => x.item_key !== itemKey.value)
  } else {
    await api.post('/api/favorites', { item_key: itemKey.value,
      kind: seriesShape.value ? 'show' : 'movie',
      title: d.value.title || '', year: Number(d.value.year) || null,
      thumb: d.value.poster || '' }).catch(() => {})
    favorites.value = [...favorites.value, { item_key: itemKey.value, kind: 'movie' }]
  }
}
async function toggleSeen() {
  if (!itemKey.value) return
  if (seenNow.value) await markUnseen(itemKey.value)
  else await markSeen({ itemKey: itemKey.value,
                        kind: seriesShape.value ? 'show' : 'movie',
                        title: d.value.title || '',
                        duration: Math.round((d.value.duration_ms || 0) / 1000) })
}

// The state of a card with episodes lives in memory (lib/channelcache): the
// pages already accumulated and the scroll the user left behind. Coming back
// from a video with the browser's arrow paints the grid at once and lands
// where the user was — no reload from zero. Any card with episodes is cached
// (a channel — declared or degraded — and a program card alike; a video's
// card is a one-off) and only in page mode (the route is what the arrow
// walks back); F5 starts fresh because the cache dies with the page.
let shownKey = ''   // the card this instance was showing (scroll bank)

function chanKey() {
  return cacheKey(props.pluginId, props.provider, refStr.value)
}
function storeCard() {
  if (props.page && (full.value?.episodes?.length))
    channelCache.put(shownKey, { detail: full.value, extraEps: extraEps.value,
                                 epPages: epPages.value,
                                 serverMore: serverMore.value,
                                 seasonEps: seasonEps.value,
                                 seasonOpen: [...seasonOpen.value],
                                 scroll: window.scrollY })
}
function bankScroll() {
  const hit = shownKey && channelCache.get(shownKey)
  if (hit) hit.data.scroll = window.scrollY
}
async function restoreScroll(y) {
  await nextTick()
  requestAnimationFrame(() => window.scrollTo(0, y))
}

// the selectors born with something chosen, like on Plex: the track marked
// default in the provider's detail() (if none, the first), and the audio/
// subs/resolution chosen last time for this item — preselected only when
// this ladder actually offers it
async function pickTracks() {
  if (!prefsReady()) await loadPrefs()
  const saved = playPrefs.value[itemKey.value] || {}
  const a = full.value?.audio || []
  const adef = a.findIndex((x) => x.default)
  audio.value = adef >= 0 ? String(adef) : (a.length ? '0' : '')
  const s = full.value?.subtitles || []
  const sdef = s.findIndex((x) => x.default)
  subs.value = sdef >= 0 ? String(sdef) : ''
  // the last pick wins over the provider's default, while the list still
  // offers it (providers reshuffle their tracks between visits). An empty
  // saved sub is NOT restored: before the selectors existed every play
  // saved «''», and honoring that would silence the provider's default for
  // everyone who ever pressed Play. Only explicit choices are memories.
  if (saved.audio && a[Number(saved.audio)]) audio.value = String(saved.audio)
  if (saved.sub && s[Number(saved.sub)]) subs.value = String(saved.sub)
  quality.value = savedQuality(saved, qualityItems.value)
}

// immediate: in page mode open is already true on mount — without this the
// route detail (plugin-ficha) never triggers the load
// Generation guard: every navigation owns the card until the next one comes
// along. A slow answer for a card the user already left (a channel's innertube
// detail, a video extraction) must never paint over the card that won — the
// owner's round trip goes video → back → grid, and the late video answer used
// to replace that restored grid with a plain card.
let cardGen = 0
watch(() => [props.open, props.item, props.refStr], async ([on]) => {
  if (!on || !refStr.value) return
  bankScroll()          // leaving a card: bank its scroll before it swaps
  const gen = ++cardGen
  const key = chanKey()
  shownKey = key
  full.value = null
  audio.value = ''
  subs.value = ''
  quality.value = ''
  epShown.value = 60
  extraEps.value = []
  epPages.value = 0
  epFailed.value = false
  serverMore.value = false
  seasonOpen.value = new Set()
  seasonEps.value = {}
  seasonBusy.value = 0
  if (!props.pluginId) return
  const hit = props.page ? channelCache.get(key) : null
  if (hit) {
    // the cache IS the answer: pages as they were, no network, no bar
    full.value = hit.data.detail
    extraEps.value = hit.data.extraEps
    epPages.value = hit.data.epPages
    serverMore.value = hit.data.serverMore
    seasonEps.value = hit.data.seasonEps || {}
    seasonOpen.value = new Set(hit.data.seasonOpen || [])
    epShown.value = (hit.data.detail.episodes?.length || 0)
      + hit.data.extraEps.length
    pickTracks()
    if (hit.data.scroll > 0) {
      restoreScroll(hit.data.scroll)
      hit.data.scroll = 0   // consumed: a later visit starts at the top
    }
    return
  }
  if (props.page) window.scrollTo(0, 0)   // a fresh card starts at its top
  loading.value = true
  try {
    const card = await api.get(`/api/plugins/${props.pluginId}/detail`,
      { provider: props.provider, ref: refStr.value })
    if (gen !== cardGen) return   // the user moved on: this answer is stale
    full.value = card
    serverMore.value = !!card.episodes_more
    await pickTracks()
    storeCard()
  } catch { /* detail with what the item brought: no tracks or episodes */ }
  finally { if (gen === cardGen) loading.value = false }
}, { immediate: true })

async function play(player) {
  busy.value = true
  try {
    // "No subtitles" chosen over a list that did have some: explicit
    // off (the relay removes DEFAULT=YES from the groups, which some
    // masters ship turned on and the player would enable by itself)
    const sub = subs.value
      || ((full.value?.subtitles || []).length ? 'none' : '')
    // the language behind each chosen index: the web player's Shaka reads
    // its own track list and can't know the card's numbering — the tag is
    // the bridge (empty when the selector had nothing to choose)
    const aList = full.value?.audio || []
    const sList = full.value?.subtitles || []
    const prefAudio = audio.value !== ''
      ? ((aList[Number(audio.value)] || {}).language || '') : ''
    const prefSubs = sub === 'none' && sList.length ? 'none'
      : (subs.value !== '' ? ((sList[Number(subs.value)] || {}).language || '') : '')
    if (itemKey.value)
      savePrefs(itemKey.value, audio.value, subs.value, quality.value)
    // resume where it was left — the plugin's mark or VA's own ledger, the
    // larger of the two (the existing plugin-VOD start= machinery cuts the
    // relay there; the web player seeks). The user saying otherwise is the
    // bar's own seek; a silent resume is the honest default.
    const start = resumeStartOf(props.item, full.value)
    await playPluginItem(props.provider, { ...d.value },
                         { audio: audio.value, subs: sub, player,
                           q: quality.value, start, prefAudio, prefSubs })
    emit('update:open', false)
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally {
    busy.value = false
  }
}

// the confirmation's hand: one channel to the plugin's endpoint. A verified
// goodbye closes the card itself — the channel is gone from the account and
// the card would be lying about it: page mode goes back to the section,
// whose cache was retired just before the way back (so the list re-reads
// WITHOUT the row), and popup mode lets the mounted grid drop its row now
// (the announce above). An unverified goodbye keeps the card open: the
// honest answer is «still listed», never a fake exit. An error shows the
// plugin's reason and leaves every cache exactly as it was.
async function doUnsub() {
  unsubBusy.value = true
  try {
    const res = await unsubscribeChannel(props.pluginId, refStr.value)
    const m = unsubMessage(res)
    const name = res?.name || d.value.title || ''
    invalidateSections(props.pluginId, props.provider)
    announceUnsubscribed({ pluginId: props.pluginId, provider: props.provider,
                           ref: refStr.value, verified: m.confirmed, name })
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t(m.key, { name }) }))
    unsubAsk.value = false
    if (m.confirmed) emit('update:open', false)
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally {
    unsubBusy.value = false
  }
}

// the confirmation's hand for a declared row action, from the card: one row,
// one action, the plugin's own endpoint (the apartado travels with it — the
// endpoint is the declaration). A verified removal retires the apartado's
// cache and announces the goodbye: a mounted grid (popup mode) drops the
// row in place, and on the page route the way back re-reads already without
// it. A verified addition keeps the row everywhere and retires the provider's
// family (the apartados that gained the row re-read on the next visit). The
// card itself stays open either way: a liked video is not a gone video. An
// error shows the plugin's reason and touches no cache.
function askMutate(m) {
  mutAsk.value = { action: m.action, label: m.label || m.action,
                   confirm: m.confirm || '', removes: m.removes }
}
async function doMutate() {
  if (!mutAsk.value) return
  mutBusy.value = true
  try {
    const res = await mutateSectionItem(props.pluginId,
      { section: props.section, ref: refStr.value, action: mutAsk.value.action })
    const m = mutateMessage(res)
    if (m.confirmed && mutAsk.value.removes)
      invalidateSection(props.pluginId, props.provider, props.section)
    else if (m.confirmed)
      invalidateSections(props.pluginId, props.provider)
    announceMutated({ pluginId: props.pluginId, provider: props.provider,
                      section: props.section, ref: refStr.value,
                      verified: m.confirmed, removes: mutAsk.value.removes })
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t(m.key, { name: d.value.title || refStr.value }) }))
    mutAsk.value = null
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally {
    mutBusy.value = false
  }
}

// the ficha rule (owner, restated 17-dic): a click on any plugin video — in
// a channel, in a program card, declared or degraded — opens its full-screen
// ficha and NEVER plays on its own. The card's own Play button is the only
// hand that starts a stream.
function onEpisode(row) {
  router.push({ path: `/plugin-ficha/${props.pluginId}/${props.provider}`,
                query: fichaQuery(row.raw) })
}

// the meta line's channel name clicked: the channel's own card, same door
// the Canales grids use. In dialog mode the card closes for the page.
function openChannel() {
  const c = channelLink.value
  if (!c || !props.pluginId) return
  if (!props.page) emit('update:open', false)
  router.push({ path: `/plugin-ficha/${props.pluginId}/${props.provider}`,
                query: { ref: c.ref, title: c.name } })
}

// the next page of a paging card: it accumulates on the list. The infinite
// scroll calls this as the sentinel comes into view; a page that arrives
// empty is the end of the channel — the loader stops even if the card still
// promises more (a lying promise must not mean hammering the plugin). A page
// that fails stops the auto-loader too: the button stands for a manual retry.
async function loadPage() {
  if (!props.pluginId || epLoading.value) return
  epLoading.value = true
  try {
    const more = await api.get(`/api/plugins/${props.pluginId}/detail`,
      { provider: props.provider, ref: refStr.value, page: epPages.value + 1 })
    const got = (more?.episodes) || []
    extraEps.value = [...extraEps.value, ...got]
    epPages.value += 1
    // the new page shows, it doesn't hide behind the client-side pagination
    epShown.value += got.length
    serverMore.value = !!more?.episodes_more && got.length > 0
    epFailed.value = false
    storeCard()
  } catch { /* the button stands: the next click tries again */ }
  finally { epLoading.value = false }
}
</script>

<template>
  <DetailShell v-if="item || full"
               :page="page" :open="open" :loading="loading"
               :hero-bg="d.backdrop || enrich?.backdrop || d.poster || ''"
               :trailer="trailer"
               :theme-song="themeSong" :theme-pending="enrichPending"
               :poster="cmeta?.avatar || d.poster || enrich?.poster || ''"
               poster-icon="mdi-puzzle-outline" poster-wide
               :poster-round="!!cmeta"
               :title="d.title" :meta-line="metaLine" :title-chips="titleChips"
               :meta-channel="channelLink"
               :genres="genres" :genre-action="false"
               :summary="cmeta?.description || d.synopsis || d.description"
               :cast="cast" :has-actions="true"
               :has-media="mediaRows.length > 0 || !!imdbUrl"
               :seasons="seriesShape ? seasonRows : []"
               :seasons-fallback="seriesArt"
               :eps-of="seasonEpsOf" :eps-busy="String(seasonBusy || '')"
               @season-toggle="toggleSeason"
               :episodes="seriesShape ? [] : episodes" :ep-shown="epShown"
               :episodes-label="cmeta ? t('channel.videos') : ''"
               :ep-more="epMore" :ep-loading="epLoading"
               :ep-failed="epFailed"
               :recs="recRows"
               :recs-title="enrich?.kind === 'tv' ? t('detail.similarSeries') : t('detail.similarMovies')"
               :recs-sub="recs.length ? t('series.relatedFrom') : ''"
               :recs-owned-label="t('series.inLibrary')"
               @open-rec="openRec($event)"
               @close="emit('update:open', false)"
               @back="emit('update:open', false)"
               @channel="openChannel"
               @episode="onEpisode" @show-more="epShown += 60"
               @load-page="loadPage">
    <template #ratings>
      <div v-if="ratingChips.length" class="hero-ratings">
        <a v-for="r in ratingChips" :key="r.label" class="rating-chip"
           :href="r.href || undefined" target="_blank" rel="noopener"
           :title="r.label">
          <BrandIcon :brand="r.brand" :size="15" />
          <b>{{ r.score }}</b>
          <span v-if="r.sub" class="rating-sub">{{ r.sub }}</span>
        </a>
      </div>
      <!-- «Otras formas de ver» fusionada: la copia de tu biblioteca abre
           primero (lo tuyo no gasta slot), luego los otros servicios con
           plugin; el de la ficha queda fuera, ya estamos aquí -->
      <div v-if="whereAny" class="where-row mt-3">
        <span class="hero-note">{{ t('where.title') }}</span>
        <button v-if="whereLib?.library_id" class="where-chip"
                :title="t('series.inLibrary')" @click="goWhereLib">
          <v-icon size="15" color="#4caf50">mdi-check-circle</v-icon>
          <span>{{ t('series.inLibrary') }}</span>
        </button>
        <button v-for="s in whereOthers" :key="s.provider_id" class="where-chip"
                :disabled="whereBusy" :title="`${s.name} · ${t(wherePkgKey(s.pkg))}`"
                @click="openWhere(s)">
          <img v-if="s.logo" :src="s.logo" :alt="s.name" />
          <span v-else>{{ s.name }}</span>
        </button>
      </div>
    </template>
    <template #actions>
      <v-select v-if="audioItems.length" v-model="audio" :items="audioItems"
                item-title="title" item-value="value" density="compact"
                variant="outlined" hide-details class="play-select"
                :label="t('play.audioTrack')" />
      <v-select v-if="(full?.subtitles || []).length" v-model="subs"
                :items="subItems" item-title="title" item-value="value"
                density="compact" variant="outlined" hide-details class="play-select"
                :label="t('play.subTrack')" />
      <v-select v-if="qualityItems.length" v-model="quality"
                :items="qualityItems" item-title="title" item-value="value"
                density="compact" variant="outlined" hide-details class="play-select"
                :label="t('play.quality')" />
      <!-- the card itself rides to the central filter (§V4.2): when the
           provider announced protection (`drm`), a Show without a ready
           webplayer is withheld — with its reason, not silently -->
      <PlayButton :playing="busy" :item="d" @play="play($event)" />
      <v-btn icon variant="text" :color="isFav ? 'error' : undefined"
             :title="t('series.favoritesOnly')" @click="toggleFav">
        <v-icon>{{ isFav ? 'mdi-heart' : 'mdi-heart-outline' }}</v-icon>
      </v-btn>
      <v-btn icon variant="text" :color="seenNow ? 'success' : undefined"
             :title="seenNow ? t('play.markUnseen') : t('play.markSeen')"
             @click="toggleSeen">
        <v-icon>{{ seenNow ? 'mdi-check-circle' : 'mdi-check-circle-outline' }}</v-icon>
      </v-btn>
      <!-- the actions the apartado declared for this row: same confirmation
           and same honest answers as on the tile (the endpoint is the
           declaration — the card just wears what the section announced) -->
      <v-btn v-for="m in declared" :key="m.action" variant="tonal"
             :color="m.removes ? 'error' : undefined"
             :prepend-icon="m.icon" :title="m.label || m.action"
             @click="askMutate(m)">
        {{ m.label || m.action }}
      </v-btn>
      <v-btn v-if="canUnsub" variant="tonal" color="error"
             prepend-icon="mdi-account-minus-outline"
             :title="t('unsub.button')" @click="unsubAsk = true">
        {{ t('unsub.button') }}
      </v-btn>
    </template>
    <template #media>
      <div class="d-flex flex-column media-rows">
        <div v-for="r in mediaRows" :key="r.k" class="media-row">
          <span class="text-medium-emphasis">{{ t(`detail.${r.k}`) }}:</span>
          {{ r.v }}
        </div>
        <a v-if="imdbUrl" :href="imdbUrl" target="_blank" rel="noopener"
           class="text-decoration-none">
          <v-icon size="13" class="mr-1">mdi-imdb</v-icon>IMDb
        </a>
      </div>
    </template>
    <!-- the single season walked in place: «mostrar más» for a card that
         answered everything at once, the card's own next page when it still
         promises more (the flat grid's pagination, worn inside the row) -->
    <template #season-foot="{ season }">
      <div v-if="singleMore && season.key === 's1'" class="text-center mt-1">
        <v-btn size="small" variant="tonal" color="primary"
               :loading="epLoading" @click="showMoreEps">
          {{ t('browse.loadMore') }}
        </v-btn>
      </div>
    </template>
  </DetailShell>

  <!-- page mode with nothing to show (detail failed and there was no item) -->
  <div v-else-if="page" class="pa-10">
    <v-progress-linear v-if="loading" indeterminate color="primary" />
    <div v-else class="text-body-2 text-medium-emphasis text-center">
      {{ t('browse.empty') }}
    </div>
  </div>

  <!-- explicit confirmation: this mutates the owner's real account -->
  <v-dialog v-model="unsubAsk" max-width="400">
    <v-card variant="flat" color="surface" class="pa-2">
      <v-card-title class="text-h6">
        {{ t('unsub.confirmTitle', { name: d.title || '' }) }}
      </v-card-title>
      <v-card-text class="text-body-2">{{ t('unsub.confirmBody') }}</v-card-text>
      <v-card-actions class="justify-end">
        <v-btn variant="text" :disabled="unsubBusy" @click="unsubAsk = false">
          {{ t('common.cancel') }}
        </v-btn>
        <v-btn color="error" :loading="unsubBusy" @click="doUnsub">
          {{ t('unsub.button') }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>

  <!-- light confirmation for a declared row action: the label says what it
       does, the body names the row — the account changes on confirm -->
  <v-dialog v-model="mutAsk" max-width="400">
    <v-card variant="flat" color="surface" class="pa-2">
      <v-card-title class="text-h6">{{ mutAsk?.label }}</v-card-title>
      <v-card-text class="text-body-2">
        {{ mutAsk?.confirm || t('mutate.confirmBody', { name: d.title || '' }) }}
      </v-card-text>
      <v-card-actions class="justify-end">
        <v-btn variant="text" :disabled="mutBusy" @click="mutAsk = null">
          {{ t('common.cancel') }}
        </v-btn>
        <v-btn :color="mutAsk?.removes ? 'error' : 'primary'" :loading="mutBusy"
               @click="doMutate">
          {{ t('mutate.confirm') }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.play-select { max-width: 170px; }
.play-select :deep(.v-field) { min-height: 40px; }

/* the media block: one line per detail the plugin really announced */
.media-rows { gap: 4px; font-size: 13.5px; }

/* hero ratings and related titles: same treatment as on the Plex detail */
.hero-ratings { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 12px; }
.rating-chip { display: inline-flex; align-items: center; gap: 6px;
  background: rgba(0, 0, 0, 0.45); border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 8px; padding: 4px 10px; font-size: 13px;
  color: inherit; text-decoration: none; }
/* «Otras formas de ver» fusionada en la ficha del plugin: la biblioteca
   primero, luego los logos de los otros servicios con plugin */
.where-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.hero-note { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.where-chip {
  display: inline-flex; align-items: center; gap: 4px; height: 26px; padding: 0 6px;
  border: 1px solid rgba(255, 255, 255, 0.18); border-radius: 6px;
  background: rgba(0, 0, 0, 0.35); color: #fff; cursor: pointer; font-size: 12px;
}
.where-chip:disabled { opacity: 0.6; cursor: default; }
.where-chip img { height: 20px; width: 20px; object-fit: contain; border-radius: 4px; }
a.rating-chip:hover { border-color: #03a9f4; color: #fff; }
.rating-chip b { font-size: 14px; }
.rating-sub { color: rgba(var(--v-theme-on-surface), 0.62); font-size: 11.5px; }
.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 2px; }
.section-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); margin-bottom: 10px; }
.rec-section { padding-top: 8px; }
</style>
