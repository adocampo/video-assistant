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
import ProviderBadge from './ProviderBadge.vue'
import PlayButton from './PlayButton.vue'
import BrandIcon from './BrandIcon.vue'
import CastRow from './CastRow.vue'
import MediaDetails from './MediaDetails.vue'
import DetailShell from './DetailShell.vue'

const props = defineProps({
  open: Boolean,
  target: Object, // { libId, ratingKey }
  page: Boolean,  // modo página: la misma ficha, a pantalla completa (ruta /movie/…)
})
const emit = defineEmits(['update:open'])

const { t, locale } = useI18n()
const router = useRouter()
const stack = ref([]) // frames: item | show+seasons | season+episodes
const loading = ref(false)
const broken = ref(new Set())

// --- reproducción (F2) ---
const audioLang = ref('')
// multicopias/partes de ficheros locales: '' = la primera (representante)
const partPath = ref('')

// --- reasignación manual de metadatos (el «fix match» de Plex) -------------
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
    stack.value = [await frameForItem(libId, it.ratingKey)]  // relaja la ficha
    window.dispatchEvent(new CustomEvent('vass:matched'))       // y la rejilla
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
// VOD de Dispatcharr: el audio se elige por PISTA (las copias X-Tream casi
// nunca traen idioma); el valor viaja como id de flujo, igual que los subs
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

const subPrep = ref(-1)   // -1 en reposo; 0..100 extrayendo subtítulos
let cancelPrep = false

// progreso mostrado: el de esta instancia del diálogo o, si la preparación la
// está corriendo una ficha anterior (el usuario cambió de sección y volvió),
// el de la tarea global viva — la barra y el botón de cancelar reaparecen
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

// pistas de subtítulo ya extraídas a la caché (precalentado o reproducción):
// la ficha lo muestra como "listos" y el selector marca las disponibles;
// "partial" = cacheada pero con pocos cues (créditos/forzada): no da servicio
const cachedSubs = ref(new Set())
const partialSubs = ref(new Set())

async function loadCachedSubs(libId, ratingKey, darr = null) {
  cachedSubs.value = new Set()
  partialSubs.value = new Set()
  try {
    // en VOD de Dispatcharr la caché de VS vive por uuid, no por librería Plex
    const url = darr
      ? `/api/darrvod/${darr.src}/subs/${darr.ctype}/${darr.uuid}`
      : `/api/subs/cached/${libId}/${ratingKey}`
    const r = await api.get(url)
    cachedSubs.value = new Set(r.cached)
    partialSubs.value = new Set(r.partial || [])
  } catch { /* si falla, sin indicador */ }
}

// gestión de la caché: reprocesar desde cero (útil cuando una extracción de
// texto salió parcial o mala; las PGS ya no pasan por caché)
const subsBusy = ref(false)
async function reprocessSubs() {
  subsBusy.value = true
  try {
    await api.delete(`/api/subs/cache/${frame().libId}/${head().ratingKey}`)
    await loadCachedSubs(frame().libId, head().ratingKey)
    if (subLang.value) await prepareSubs()   // la barra de progreso lo muestra
    await loadCachedSubs(frame().libId, head().ratingKey)
  } catch { /* qué hacer */ } finally { subsBusy.value = false }
}

// Deja los subs en caché antes de reproducir: la extracción es una lectura
// completa del fichero (≈1-3 min), así que mostramos progreso y esperamos.
// true = listos (o no había nada que hacer); false = cancelado o falló.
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
    // la barra global enseña el progreso aunque se cierre la ficha: el bucle
    // sigue aquí (vivo en este cierre) y el vídeo se manda solo cuando estén
    startTask(tid, t('play.subsPreparingOf', { title: head().title, pct: 0 }))
    try {
      for (;;) {
        await new Promise((r) => setTimeout(r, 2000))
        if (cancelPrep || isCancelled(tid)) return false
        let s
        try {
          s = await api.get(`/api/subs/status/${pr.job}`)
        } catch { return true }   // si VASS reinició, adelante sin esperar más
        subPrep.value = s.pct || 0
        updateTask(tid, { label: t('play.subsPreparingOf', { title: head().title, pct: s.pct || 0 }) })
        if (s.state === 'ready') {
          // ¿la pista que acabamos de extraer es en realidad un SRT de créditos?
          await loadCachedSubs(frame().libId, head().ratingKey)
          if (partialSubs.value.has(String(subLang.value))) prepPartial = true
          return true
        }
        if (s.state === 'error') return false
      }
    } finally { endTask(tid) }
  })
}

// --- VS de un VOD de Dispatcharr: hay que demuxear la pista desde el MKV
// remoto (varios minutos la primera vez, cacheada para siempre después);
// mismo baile de progreso que prepareSubs ===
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
        } catch { return true }   // VASS reinició: adelante, el relay re-extrae si hace falta
        subPrep.value = s.pct || 0
        updateTask(tid, { label: t('play.subsPreparingOf', { title: it.title, pct: s.pct || 0 }) })
        if (s.state === 'ready') {
          // el ✓ de la pista aparece sin reabrir la ficha
          const id = String(subs()[pos]?.id)
          if (id) cachedSubs.value = new Set([...cachedSubs.value, id])
          return true
        }
        if (s.state === 'error') return false
      }
    } finally { endTask(tid) }
  })
}

// con grupo en la barra, el botón principal reproduce directo al primario
// (+N): esa lógica vive ahora en PlayButton, compartido con la ficha a
// pantalla completa

// --- visionado: reanudar y marcar --------------------------------------------
function playTarget() {
  const it = head()
  if (it._darr)
    return { kind: 'darrvod', src_id: it._darr.src, ctype: it._darr.ctype,
             uuid: it._darr.uuid, title: it.title,
             lib_id: frame().libId, rating_key: it.ratingKey, // la barra ampliada pide la ficha por aquí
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
// manda nuestro estado; si no lo tenemos, lo que ya sabe Plex (los ficheros
// locales, claro, solo saben de lo que se vea por aquí)
const seen = computed(() => {
  const it = head()
  if (!it) return false
  return seenFor(watchKey.value, it._fs ? false : !!it.viewCount)
})
const watchPct = computed(() => (seen.value ? 0 : progressPct(watchKey.value)))
const resumeAsk = ref(null)   // { at, player } mientras preguntamos

async function toggleSeen() {
  const it = head()
  if (seen.value) {
    await markUnseen(watchKey.value)
    // si la temporada o la serie estaban marcadas enteras por VASS, ya no lo están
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
    // si hay punto guardado (el nuestro, o el que Plex tiene del ítem),
    // preguntamos: continuar o empezar de cero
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
      // VOD de Dispatcharr: la pista se extrae del MKV remoto (la primera vez
      // tarda: hay que demuxear la peli entera); lista ya, en el navegador
      // viaja de lado como <track> y en aparatos externos el relay la quema
      if (await prepareDarrSubs()) {
        const pos = darrSubPos()
        if (pos >= 0 && p.kind === 'browser') subsVtt = darrVttUrl(pos)
      } else subsWarn = true
    } else if (subLang.value && !(await prepareSubs())) subsWarn = true
    // metadatos para la barra: título, línea secundaria, póster y fanart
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
    // como en MA: al reproducir el diálogo se cierra y queda la barra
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
    // la ficha puede ya no estar abierta (el usuario cambió de sección mientras
    // se preparaban los subs): el fallo tiene que verse igualmente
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
  loadWatch()      // el reanudar pregunta por el punto fresco, no el de cuando cargó la página
  loadSettings()   // el toggle PGS puede haber cambiado desde otra pantalla
  refreshPlayers()
  try {
    stack.value = [await frameForItem(props.target.libId, props.target.ratingKey)]
    // si está partida, empezar por la primera parte
    partPath.value = stack.value[0]?.item?._fs?.parts?.[0]?.path || ''
    if (props.page) {   // la ficha a pantalla completa también da favorito
      api.get('/api/favorites').then((f) => { favorites.value = f }).catch(() => {})
      api.get('/api/libraries').then((ls) => {
        libInfo.value = ls.find((x) => x.id === props.target.libId) || null
      }).catch(() => {})
    }
    // pistas de la vez anterior: idioma de audio y subtítulo precargados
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
// immediate: en modo página (ruta directa) el componente nace ya abierto y
// nadie vuelve a tocar las props; en modo diálogo target arranca null y no
// hace nada hasta el primer clic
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
// reparto: `cast` es la forma Plex (con foto); `Roles` la de los ficheros
// sin match fresco — la ficha las pinta igual, sin foto si no hay
const castList = computed(() => {
  const h = head()
  return h.cast?.length ? h.cast : h.Roles || []
})
// chapa de origen de la ficha: la librería del ítem (mapa compartido de la SPA)
const prov = computed(() => libProviders().value[frame()?.libId] || 'other')

// modo página sobre un episodio: miga Series → serie → temporada, navegable
// (la ruta /movie/… no dice de qué serie viene: la dice el propio episodio)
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
  // (título e icono los decide ya el caparazón: la ruta /movie/… lleva
  // libId y el toolbar muestra la categoría desde el primer fotograma)
  onUnmounted(() => { if (crumbs.value === myCrumbs) crumbs.value = [] })
}
const parts0 = () => {
  const it = frame()?.type === 'item' ? frame().item : null
  return (it?.media || []).flatMap((m) => m.parts || [])
}
const audios = () => parts0().flatMap((p) => p.audio_streams || [])
const subs = () => parts0().flatMap((p) => p.subtitle_streams || [])
// ficheros partidos en varias partes (pt1/pt2, CD1/CD2…): la ficha deja
// elegir cuál reproducir; el grid siempre abre con la primera
const parts = () => (frame().type === 'item' ? (head()._fs?.parts || []) : [])
// pistas de subtítulo utilizables: las de texto siempre; las de imagen (PGS)
// solo si el ajuste global está activado — se queman vía pgssub→libass, más
// caro. Si hay varias en el mismo idioma se listan aparte y se pide la pista
// exacta por id de Plex, porque la primera no siempre es la completa
const TEXT_SUBS = new Set(['subrip', 'ass', 'ssa', 'srt', 'webvtt', 'mov_text'])
const PGS_SUBS = new Set(['hdmv_pgs_subtitle', 'pgs'])
const isPgs = (s) => PGS_SUBS.has(s?.codec)
const subUsable = (s) => TEXT_SUBS.has(s.codec)
  || (gsettings.value.pgsSubs && PGS_SUBS.has(s.codec))
const selIsPgs = () => isPgs(subs().find((x) => String(x.id) === String(subLang.value)))
// muchas ripificaciones no marcan el flag forced en el contenedor y lo dejan
// solo en el título de la pista ("Spanish Forced", "Forzados"...): vale igual
const subForced = (s) => s.forced || /forc|forz/i.test(s.title || '')
const subTracks = () => {
  // las pistas sin idioma (típico en copias X-Tream) también entran: sin ellas
  // la lista enseñaría pistas que el selector no ofrece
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

// los géneros llevan al catálogo filtrado (pelis o series según el tipo)
function goGenre(g) {
  const base = head().kind === 'movie' ? '/movies' : '/series'
  emit('update:open', false)
  router.push({ path: base, query: { genre: g } })
}

// --- relacionadas: en modo página, las pelis también tienen las suyas -----
const recs = ref([])
const recsIn = ref({})
const movieTmdbId = computed(() => {
  const g = (head()?.guids || []).find((x) => x.startsWith('tmdb://'))
  return g ? Number(g.slice(7)) : null
})
watch(() => [props.open && props.page, movieTmdbId.value], async ([on, id]) => {
  recs.value = []
  recsIn.value = {}
  if (!on || !id) return
  try {
    const r = await api.get(`/api/tmdb/movie/${id}/recommendations`,
                            { lang: locale.value })
    recs.value = r || []
    if (recs.value.length)   // cuáles ya tienes (banda verde)
      api.get('/api/inlibrary',
              { movie: recs.value.map((x) => x.tmdb_id).join(',') })
        .then((m) => { recsIn.value = m || {} }).catch(() => {})
  } catch { /* TMDB caído: ficha sin relacionadas */ }
}, { immediate: true })

// --- ficha a pantalla completa: lo mismo que luce la ficha de serie ---------
// favorito, valoraciones externas, fanart de respaldo y «de dónde sale cada
// dato»; todo ello en el mismo orden de filas para que las dos fichas hermanas
// se vean igual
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
  } catch { /* qué hacer */ }
}
// los dos iconos de la ficha de serie: marcar y desmarcar, cada uno al suyo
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
watch(() => [props.open && props.page, movieTmdbId.value], async ([on, id]) => {
  tmdb.value = null
  ratings.value = {}
  if (!on || !id) return
  const lang = locale.value
  tmdb.value = await api.get(`/api/tmdb/movie/${id}`, { lang }).catch(() => null)
  ratings.value = await api.get(`/api/tmdb/ratings/movie/${id}`, { lang })
    .catch(() => ({}))
}, { immediate: true })

// --- lo que el shell pide ya normalizado ---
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
  <!-- La presentación vive en DetailShell (una plantilla para todas las
       fichas); aquí queda la lógica Plex: stack, visionado, subtítulos y
       fix-match, que entran por los slots del shell -->
  <DetailShell v-if="frame()"
               :page="page" :open="open" :loading="loading"
               :can-back="stack.length > 1"
               :hero-bg="heroBg" :poster="posterSrc" :title="head().title"
               :provider="prov" :title-chips="titleChips" :meta-line="metaLine"
               :genres="head().genre || []" :summary="head().summary"
               :cast="castList"
               :has-actions="frame().type === 'item'"
               :has-media="frame().type === 'item'"
               @close="close" @back="back" @genre="goGenre">

    <!-- miga interna de la ficha-página (episodio): Series › serie › temporada -->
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
      </div>
    </template>

    <!-- las pistas viajan junto al botón: parte (si hay varias), audio y
         subtítulos, y a reproducir; en página, además, favorito y visto -->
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

    <!-- corregir match (TMDB) en ficheros locales -->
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

    <!-- temporadas y episodios: la navegación propia de Plex -->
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

    <!-- relacionadas y de dónde viene cada dato (el modo página las pide) -->
    <template #after>
      <div v-if="recs.length" class="page-body rec-section">
        <div class="section-head">{{ t('tmdbd.related') }}</div>
        <div class="section-sub">{{ t('series.relatedFrom') }}</div>
        <div class="rec-grid">
          <div v-for="r in recs" :key="r.tmdb_id" class="rec-card"
               @click="router.push(`/tmdb/movie/${r.tmdb_id}`)">
            <div class="rec-img" :class="{ owned: recsIn[`movie:${r.tmdb_id}`] }">
              <img :src="r.poster" loading="lazy" :alt="r.title" />
              <div v-if="recsIn[`movie:${r.tmdb_id}`]" class="rec-owned">
                <v-icon size="13">mdi-check-circle</v-icon>
                {{ t('series.inLibrary') }}
              </div>
            </div>
            <div class="rec-title text-truncate">{{ r.title }}</div>
            <div class="rec-year">{{ r.year || '' }}</div>
          </div>
        </div>
      </div>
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

  <!-- modo página aún sin ficha cargada: solo la barra -->
  <div v-else-if="page" class="pa-4">
    <v-progress-linear indeterminate color="primary" />
  </div>

  <!-- ¿continuar por donde íbamos? (la pregunta sale al pulsar play con punto
       guardado; cambiar de reproductor desde la barra no pregunta: reanuda) -->
  <v-dialog :model-value="!!resumeAsk" max-width="420" persistent>
    <v-card v-if="resumeAsk" :title="t('play.resumeQ')" prepend-icon="mdi-bookmark-check">
      <v-card-text>{{ t('play.resumeSub', { time: fmtResume(resumeAsk.at) }) }}</v-card-text>
      <v-card-actions>
        <v-spacer />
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
/* estilos del contenido de los slots: viajan con esta casa porque el
   slot se compilea aquí (page-crumbs, valoraciones, selectores de pistas,
   avisos, fix-match, temporadas/episodios, relacionadas y proveedores).
   section-head y page-body se duplican del shell: las usan bloques propios */
.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 2px; }
.page-body { padding: 0; }
.page-crumbs { display: flex; align-items: center; flex-wrap: wrap;
  font-size: 13px; color: #b8b8b8; margin-bottom: 6px; min-width: 0; }
.pcrumb { cursor: pointer; white-space: nowrap; }
.pcrumb:hover { color: #fff; text-decoration: underline; }
.pcrumb-sep { margin: 0 6px; opacity: 0.45; }

.hero-ratings { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 12px; }
.rating-chip { display: inline-flex; align-items: center; gap: 6px;
  background: rgba(0, 0, 0, 0.45); border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 8px; padding: 4px 10px; font-size: 13px;
  color: inherit; text-decoration: none; }
a.rating-chip:hover { border-color: #03a9f4; color: #fff; }
.rating-chip b { font-size: 14px; }
.rating-sub { color: rgba(var(--v-theme-on-surface), 0.62); font-size: 11.5px; }

.play-select { max-width: 170px; }
/* compact + label flotante: el hueco de la etiqueta estira el campo; sin
   ella (como aquí) el bloque mide menos que el botón de al lado */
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

/* panel «corregir match»: resultados apilados con mini-póster */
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
.rec-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(150px, 46vw), 1fr));
  gap: 18px 14px; margin-top: 14px;
}
.rec-card { cursor: pointer; min-width: 0; }
.rec-img {
  position: relative;
  aspect-ratio: 2 / 3; border-radius: 8px; overflow: hidden;
  background: rgb(var(--v-theme-surface)); transition: transform 0.15s, box-shadow 0.15s;
}
.rec-img.owned { outline: 2px solid #4caf50; outline-offset: -2px; }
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
.provider-row { display: flex; gap: 16px; align-items: flex-start;
  padding: 14px 8px; border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.12); }
.provider-icon { color: rgba(var(--v-theme-on-surface), 0.62); margin-top: 2px; }
.provider-main { min-width: 0; }
.provider-title { font-size: 14px; }
.provider-uri { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); word-break: break-all;
  text-decoration: none; }
a.provider-uri:hover { color: #03a9f4; }
</style>
