<script setup>
// Barra de reproducción única estilo Music Assistant: fanart + título a la
// izquierda (el fondo de la barra es el propio fanart difuminado), controles
// centrales con play grande + stop y progreso debajo, y a la derecha volumen y
// reproductor con popups anclados justo encima de sus iconos. Sirve tanto al
// reproductor Web como a los externos (sensores HA): estos últimos admiten
// pausa/reanudar y volumen si su config los declara (el Show, vía HA).
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  players, nowPlaying, stopOn, playCtx, pauseOn, resumeOn, seekOn, playerIcon,
  groupInfo, aggNow, refreshNow,
} from '../lib/players'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import {
  webPlayer, attachVideo, togglePlay, seekTo, setVolume, toggleMute, stopWeb,
} from '../lib/webplayer'
import VolumePopup from './VolumePopup.vue'
import PlayersPopup from './PlayersPopup.vue'
import GroupPopup from './GroupPopup.vue'
import BrandIcon from './BrandIcon.vue'

const { t } = useI18n()
const videoEl = ref(null)
const expanded = ref(false)
// popups: uno por contexto (barra colapsada / fullscreen web / fullscreen ext)
const volD = ref(false)
const playD = ref(false)
const groupD = ref(false)
const fsVolD = ref(false)
const fsPlayD = ref(false)
const extPlayD = ref(false)
const extGroupD = ref(false)

onMounted(() => attachVideo(videoEl.value))
onUnmounted(() => attachVideo(null))

// --- ¿dónde suena esto? ---
const browserPlayer = computed(() =>
  players.value.find((p) => p.kind === 'browser') || { name: 'Web', kind: 'browser' })
const extNow = computed(() => {
  const es = nowPlaying.value.filter((n) =>
    (n.playing || n.paused) && n.kind !== 'browser')
  if (!es.length) return null
  // si controlamos un grupo (entidad o efímero), la barra muestra el estado
  // combinado de los nuestros, no el primer miembro que aparezca
  const ids = groupInfo().ids
  const mine = es.filter((n) => ids.includes(n.id))
  const pick = mine.length ? mine : es
  return pick.length > 1 ? aggNow(pick.map((n) => n.id)) : pick[0]
})
const isWeb = computed(() => webPlayer.active)
const active = computed(() => isWeb.value || !!extNow.value)
// reproductor que la barra controla: el seleccionado si algo le corresponde
// (suyo o de su grupo), si no el que suena en otro sitio, si no el navegador
const activePlayer = computed(() => {
  const sel = players.value.find((p) => p.id === playCtx.playerId) || null
  if (sel?.kind === 'group') return sel
  if (isWeb.value && sel?.kind === 'browser') return sel
  if (extNow.value) {
    if (sel && groupInfo().ids.includes(extNow.value.id)) return sel
    return extNow.value
  }
  return sel || browserPlayer.value
})
// cuántos aparatos obedece al mando: 1 suelto, N agrupados
const groupCount = computed(() => {
  const ap = activePlayer.value
  if (!ap) return 1
  const ent = players.value.find((p) => p.id === ap.id)
  if (ent?.kind === 'group') return (ent.members || []).length || 1
  if (ap.id === playCtx.playerId) return 1 + (playCtx.group || []).length
  return 1
})
// entradas para la hoja de volumen: un slider por miembro controlado
const volMembers = computed(() => {
  const ap = activePlayer.value
  let ids
  const ent = players.value.find((p) => p.id === ap?.id)
  if (ent?.kind === 'group') ids = ent.members || []
  else if (ap && ap.id === playCtx.playerId) ids = groupInfo().ids
  else ids = ap ? [ap.id] : []
  return ids.map((id) => {
    const p = players.value.find((x) => x.id === id)
    const entry = nowPlaying.value.find((n) => n.id === id)
    return { id, name: p?.name || entry?.name || `#${id}`,
             web: p?.kind === 'browser', entry }
  })
})
const shownTitle = computed(() =>
  isWeb.value ? webPlayer.title : (extNow.value?.title || playCtx.title))
const shownSub = computed(() => isWeb.value ? '' : (extNow.value?.name || ''))
const leftArt = computed(() => playCtx.art || playCtx.thumb)
watch(active, (a) => { if (!a) expanded.value = false })

// --- centrado del preview sobre la barra de progreso ---
// La zona central de la barra no cae en el centro de la ventana (la meta
// izquierda y los iconos derechos tienen anchos distintos), así que medimos
// su centro real y le colocamos ahí el escenario. ResizeObserver: el ancho
// cambia al llenar título/reproductor o al plegar el drawer.
const centerEl = ref(null)
const stageLeft = ref(null)
let centerRO = null
function centerStage() {
  const el = centerEl.value
  if (!el) return
  const r = el.getBoundingClientRect()
  stageLeft.value = r.left + r.width / 2
}
watch(active, () => nextTick(centerStage))
onMounted(() => {
  centerStage()
  centerRO = new ResizeObserver(centerStage)
  if (centerEl.value) centerRO.observe(centerEl.value)
  window.addEventListener('resize', centerStage)
})
onUnmounted(() => {
  centerRO?.disconnect()
  window.removeEventListener('resize', centerStage)
})
const stageStyle = computed(() =>
  stageLeft.value && !(expanded.value && isWeb.value)
    ? { left: stageLeft.value + 'px' } : {})

function stopAll() {
  if (isWeb.value) {
    const p = players.value.find((x) => x.kind === 'browser')
    if (p) stopOn(p.id)   // stopOn también llama stopWeb para el browser
    else stopWeb()
  } else if (extNow.value) stopOn(extNow.value.id)
  // red de seguridad: si el mando por primario no llegó a algún miembro
  // (p. ej. el Web seguía sonando), se para aquí
  if (playCtx.group?.length) {
    for (const id of [playCtx.playerId, ...playCtx.group]) {
      const n = nowPlaying.value.find((x) => x.id === id)
      if (n?.playing || n?.paused) stopOn(id)
    }
  }
  if (webPlayer.active) stopWeb()
}

// botón grande: play/pausa en Web; pausa/reanudar en externos que la
// soportan (el Show); stop donde el aparato no tiene pausa (genéricos).
// Con grupo manda sobre el estado COMBINADO: pausa todo o reanuda todo —
// si cada aparato mirara su propio estado, uno pausado y otro sonando
// invertirían el sentido del botón con cada pulsación.
function groupPlaying() {
  return !!extNow.value?.playing || (isWeb.value && webPlayer.playing)
}
function bigBtn() {
  if (groupCount.value > 1) {
    const pause = groupPlaying()
    if (isWeb.value && webPlayer.playing === pause) togglePlay()
    if (!extNow.value) return
    if (pause) { if (!extNow.value.paused) pauseOn(extNow.value.id) }
    else { if (!extNow.value.playing) resumeOn(extNow.value.id) }
    return
  }
  if (isWeb.value) togglePlay()
  else if (extNow.value?.supports_pause) {
    if (extNow.value.paused) resumeOn(extNow.value.id)
    else pauseOn(extNow.value.id)
  } else stopAll()
}
const bigIcon = computed(() => {
  if (groupCount.value > 1) return groupPlaying() ? 'mdi-pause' : 'mdi-play'
  if (isWeb.value) return webPlayer.playing ? 'mdi-pause' : 'mdi-play'
  if (!active.value) return 'mdi-play'
  return extNow.value?.supports_pause
    ? (extNow.value.paused ? 'mdi-play' : 'mdi-pause')
    : 'mdi-stop'
})
const bigTitle = computed(() => {
  if (groupCount.value > 1) return groupPlaying() ? t('play.pause') : t('play.resume')
  if (isWeb.value) return webPlayer.playing ? t('play.pause') : t('play.play')
  if (!active.value) return t('play.play')
  if (extNow.value?.supports_pause) return extNow.value.paused ? t('play.resume') : t('play.pause')
  return t('play.stop')
})

// --- ficha del «now playing» externo: póster + detalle Plex al ampliar ---
const fullDetail = ref(null)
let fullKey = ''
// la ficha TMDB de un fichero suelto (playCtx.meta) se disfraza de detalle
// Plex: la barra ampliada no necesita saber de dónde salió cada campo
function fichaFromFile(m) {
  if (!m) return null
  const ep = m.type === 'episode'
  return {
    kind: ep ? 'episode' : 'movie',
    title: ep ? (m.episode_title || m.title) : m.title,
    grandparentTitle: ep ? m.title : '',
    parentTitle: ep ? m.title : '',
    parentIndex: m.season,
    index: m.episode,
    year: m.year,
    genre: m.genres || [],
    summary: m.overview,
    rating: m.rating,
    thumb: m.poster, // URL absoluta del CDN: fichaPoster la pasa directa
    duration: 0,
    guids: m.tmdb_id ? [`tmdb://${m.tmdb_id}`] : [],
    library_id: null,
  }
}
watch([expanded, active], async ([ex, ac]) => {
  if (!(ex && ac && !isWeb.value)) return
  const tg = playCtx.target
  if (tg?.kind === 'file') {
    fullKey = ''
    fullDetail.value = fichaFromFile(playCtx.meta)
    return
  }
  // darr VOD comparte la ruta de detalle Plex (/api/libraries/{lib}/item/{rk}):
  // la ficha enriquecida con TMDB sale igual de forma
  if (tg?.kind !== 'plex' && tg?.kind !== 'darrvod') { fullDetail.value = null; fullKey = ''; return }
  const key = `${tg.lib_id}:${tg.rating_key}`
  if (fullKey === key) return
  fullKey = key
  try { fullDetail.value = await api.get(`/api/libraries/${tg.lib_id}/item/${tg.rating_key}`) }
  catch { fullDetail.value = null }
}, { immediate: true })
const fichaPoster = computed(() => {
  const d = fullDetail.value
  if (!d) return ''
  if ((d.thumb || '').startsWith('http')) return d.thumb // CDN de TMDB, sin proxy
  return imgUrl(d.library_id ?? playCtx.target?.lib_id, d.thumb)
})
const fichaTitle = computed(() =>
  fullDetail.value?.grandparentTitle || fullDetail.value?.title || '')
const fichaEp = computed(() => {
  const d = fullDetail.value
  if (!d || d.kind !== 'episode') return ''
  const te = `T${String(d.parentIndex ?? 0).padStart(2, '0')} · E${String(d.index ?? 0).padStart(2, '0')}`
  return [d.parentTitle, te].filter(Boolean).join(' · ')
})
const fichaMeta = computed(() => {
  const d = fullDetail.value
  if (!d) return []
  return [
    d.year,
    (d.genre || []).slice(0, 3).join(', '),
    d.contentRating,
    fmtDuration(d.duration),
  ].filter(Boolean)
})
// enlaces desde los GUIDs de Plex (imdb://, tmdb://) con su puntuación:
// los mismos chips con logo que en las fichas (TMDB manda la nota que ya
// trae el ítem; IMDb y RT llegan de OMDb/RT vía el tmdb_id)
const fichaRatings = ref({})
watch(fullDetail, async (d) => {
  fichaRatings.value = {}
  const g = (d?.guids || []).find((x) => x.startsWith('tmdb://'))
  if (!g) return
  const kind = d.kind === 'episode' || d.kind === 'show' ? 'tv' : 'movie'
  try {
    fichaRatings.value = await api.get(`/api/tmdb/ratings/${kind}/${g.slice(7)}`)
  } catch { /* sin valoraciones externas */ }
})
const fichaChips = computed(() => {
  const d = fullDetail.value
  if (!d) return []
  const g = d.guids || []
  const r = fichaRatings.value
  const out = []
  const tmdb = g.find((x) => x.startsWith('tmdb://'))
  if (tmdb && d.rating)
    out.push({ brand: 'tmdb', label: 'TMDB',
               href: `https://www.themoviedb.org/${d.kind === 'episode' ? 'tv' : 'movie'}/${tmdb.slice(7)}`,
               score: Number(d.rating).toFixed(1) })
  if (r.imdb) {
    const imdb = g.find((x) => x.startsWith('imdb://'))
    out.push({ brand: 'imdb', label: 'IMDb',
               href: imdb ? `https://www.imdb.com/title/${imdb.slice(7)}/` : '',
               score: r.imdb.score, sub: r.imdb.votes })
  }
  if (r.rt)
    out.push({ brand: 'rt', label: 'Rotten Tomatoes', href: r.rt.url || '',
               score: r.rt.score, sub: r.rt.avg ? r.rt.avg + '/10' : '' })
  return out
})
// las miniaturas del reparto vienen o como ruta Plex (/library/threads/…,
// que pasa por nuestro proxy con token) o ya como URL pública del CDN de
// Plex metadata: esta última va directa al navegador
const castThumb = (path) => {
  if (!path) return ''
  if (path.startsWith('http')) return path
  return imgUrl(fullDetail.value?.library_id ?? playCtx.target?.lib_id, path)
}
// duración: mejor la que sabe la sesión viva (servidor); playCtx solo de red
const extDur = computed(() => extNow.value?.duration || playCtx.duration || 0)
// posición en vivo: la del último sondeo + lo que ha pasado desde entonces
// (solo si está sonando; en pausa se queda congelada). El sondeo de 5 s
// sigue siendo la verdad: esto es pintura, no contabilidad
const nowTick = ref(Date.now())
let tickT = null
onMounted(() => { tickT = setInterval(() => { nowTick.value = Date.now() }, 1000) })
onUnmounted(() => clearInterval(tickT))
const extPos = computed(() => {
  const n = extNow.value
  if (!n || n.position == null) return null
  // en pausa o buffering el aparato no avanza: congelar aquí en vez de
  // interpolar (si no, los re-bufferizos del seek adelantan la barra)
  if (n.paused || n.state === 'buffering') return n.position
  const extra = Math.max(0, (nowTick.value - (n._posTs || nowTick.value)) / 1000)
  const p = n.position + extra
  return extDur.value ? Math.min(p, extDur.value) : p
})
// --- seek externo (Show): el aparato no sabe saltar, el servidor para y
// relanza con offset. La barra local se adelanta al destino (optimista) y el
// servidor corrige de fondo; durante el arrastre el pulgar manda ===
const toast = (msg) => window.dispatchEvent(new CustomEvent('vass:toast', { detail: msg }))
const extSeekPos = ref(0)
const extDragging = ref(false)
watch(extPos, (p) => {
  if (!extDragging.value && p != null) extSeekPos.value = Math.round(p)
})
async function extSeekTo(pos) {
  const n = extNow.value
  if (!n || !n.supports_seek) return
  pos = Math.max(0, Math.round(pos))
  if (extDur.value) pos = Math.min(pos, extDur.value)
  extSeekPos.value = pos
  if (isWeb.value) seekTo(pos)   // con grupo: la pestaña web viaja también
  try {
    const r = await seekOn(n.id, pos)
    if (r?.downgraded) toast(t('play.seekDowngrade'))
    if (r?.errors?.length) toast(t('play.groupPartial', { errors: r.errors.join('; ') }))
  } catch (e) {
    toast(t('play.seekFailed', { error: e.message }))
    refreshNow()   // el optimismo era mentira: volver a la verdad
  }
}
function onExtSeekEnd(v) {
  extDragging.value = false
  extSeekTo(Array.isArray(v) ? v[0] : v)
}
function extNudge(delta) {
  extSeekTo((extPos.value ?? 0) + delta)
}
// chips de audio/subs elegidos; si los subs se pidieron por id de pista
// (número) no hay idioma que mostrar: solo la etiqueta
const trackChips = computed(() => {
  const out = []
  if (playCtx.audio) out.push(/^\d+$/.test(playCtx.audio)
    ? t('play.audioTrack')
    : `${t('play.audioTrack')} · ${playCtx.audio.toUpperCase()}`)
  if (playCtx.subs) {
    out.push(/^\d+$/.test(playCtx.subs)
      ? t('play.subTrack')
      : `${t('play.subTrack')} · ${playCtx.subs.toUpperCase()}`)
  }
  return out
})

const fmt = (s) => {
  s = Math.max(0, Math.floor(s || 0))
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60
  const mm = String(m).padStart(2, '0'), ss = String(sec).padStart(2, '0')
  return h ? `${h}:${mm}:${ss}` : `${m}:${ss}`
}
const viaLabel = computed(() => ({
  direct: t('play.viaDirect'), proxy: t('play.viaProxy'),
  file: t('play.viaFile'), darr: t('play.viaLive'), remux: t('play.viaRemux'),
}[webPlayer.via] || webPlayer.via))

let nudgeT = null
let nudgeTo = null   // destino del flechazo pendiente mientras coalescemos
function onSeekEnd(v) {
  dragging.value = false
  seekTo(Array.isArray(v) ? v[0] : v)
}
// v-slider NO emite 'change' en Vuetify 3 (solo start/end/update) y con
// binding de un solo sentido el pulgar rebota al soltar: v-model local + @end.
// seekPos es local para que el pulgar no salte mientras el proxy reinicia la
// sesión; mientras dura el arrastre sync no debe pisarlo
const seekPos = ref(0)
const dragging = ref(false)
watch(() => [webPlayer.active, webPlayer.currentTime], ([a, t2]) => {
  if (a && !dragging.value && nudgeTo === null) seekPos.value = t2
})

// --- volumen ---
const volPct = computed(() => {
  if (isWeb.value) return Math.round((webPlayer.muted ? 0 : webPlayer.volume) * 100)
  const v = extNow.value?.volume
  return v == null ? null : Math.round(v * 100)
})
const volIcon = computed(() => {
  const v = isWeb.value ? (webPlayer.muted ? 0 : webPlayer.volume) : extNow.value?.volume
  return !v ? 'mdi-volume-off' : 'mdi-volume-high'
})

// --- pantalla completa: a pantalla en el viewport (in-app: los popups
// anclados deben seguir viéndose) y, si el navegador lo permite, Fullscreen
// API de verdad sobre <html>. iOS no deja fullscreen de documentos: queda el
// modo in-app a 100vh, que es lo máximo que ofrece Safari ---
async function enterFs() {
  try { await document.documentElement.requestFullscreen({ navigationUI: 'hide' }) }
  catch { /* iOS y compañía: seguimos in-app */ }
}
function exitFs() {
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
}
function toggleFs() {
  expanded.value = !expanded.value
  if (expanded.value) enterFs()
  else exitFs()
}
// si el usuario sale del fullscreen a su manera (ESC, gesto del navegador),
// recogemos el modo expandido para que no quede desincronizado
function onFsChange() {
  if (!document.fullscreenElement && expanded.value && isWeb.value) {
    expanded.value = false
  }
}
function onVideoClick() {
  if (!isWeb.value) return
  if (expanded.value) togglePlay()   // en grande, clic en el vídeo = play/pausa
  else toggleFs()
}

// en pantalla completa los controles se ocultan solos tras unos segundos
// (en dispositivos de tacto se quedan siempre visibles: no hay hover con el
// que «despertarlos» sin acabar pausando el vídeo)
const touchDev = window.matchMedia('(hover: none)').matches
const idle = ref(false)
let idleT = null
function poke() {
  idle.value = false
  clearTimeout(idleT)
  if (!touchDev && expanded.value && webPlayer.playing)
    idleT = setTimeout(() => { idle.value = true }, 3000)
}
watch([expanded, () => webPlayer.playing], poke)

function onKey(e) {
  if (!active.value) return
  const tag = e.target.tagName
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) return
  // si el foco está en un slider, sus flechas nativas ya lo ajustan (y en el
  // de progreso disparan @end → seek); no duplicar la acción
  if (e.target.closest?.('.v-slider')) return
  if (e.key === ' ' && isWeb.value) { e.preventDefault(); togglePlay() }
  else if (e.key === 'f' || e.key === 'F') { e.preventDefault(); toggleFs() }
  else if (e.key === 'Escape') expanded.value = false
  // flechas: ±10 s de avance/retroceso y ±5% de volumen (solo reproductor Web)
  else if (isWeb.value && ['ArrowLeft', 'ArrowRight'].includes(e.key)) {
    if (!webPlayer.seekable) return
    e.preventDefault()
    const d = e.key === 'ArrowRight' ? 10 : -10
    // base = objetivo del nudge pendiente (si lo hay): durante la coalescencia
    // currentTime sigue tickeando y el watch de sync pisaría seekPos entre
    // pulsaciones, de modo que 4 flechazos rápidos sumarían sobre el mismo punto
    const base = nudgeTo ?? (seekPos.value || webPlayer.currentTime)
    const to = Math.min(Math.max(0, base + d), webPlayer.duration || 1e9)
    nudgeTo = to
    seekPos.value = to   // mover el pulgar ya: el seek del proxy tarda en responder
    // cada seek destruye y relanza la sesión de transcode: si el usuario
    // mantiene la flecha (auto-repeat) o pulsa rápido, coalescer en un solo
    // relanzamiento o la reproducción se peta entre destrucciones encadenadas
    clearTimeout(nudgeT)
    nudgeT = setTimeout(() => { nudgeTo = null; seekTo(seekPos.value) }, 450)
    poke()
  } else if (isWeb.value && ['ArrowUp', 'ArrowDown'].includes(e.key)) {
    e.preventDefault()
    const v = (webPlayer.muted ? 0 : webPlayer.volume) + (e.key === 'ArrowUp' ? 0.05 : -0.05)
    setVolume(Math.min(1, Math.max(0, v)))
    poke()
  }
}
onMounted(() => {
  window.addEventListener('keydown', onKey)
  document.addEventListener('fullscreenchange', onFsChange)
})
onUnmounted(() => {
  window.removeEventListener('keydown', onKey)
  document.removeEventListener('fullscreenchange', onFsChange)
})
onUnmounted(() => {
  window.removeEventListener('keydown', onKey)
  clearTimeout(idleT)
  clearTimeout(nudgeT)
})
</script>

<template>
  <!-- Teleport fuera de v-main: el fullscreen in-app y los popups siempre
       relativos al viewport, sin contextos de apilamiento del shell -->
  <Teleport to="body">
    <!-- escenario del vídeo web: preview grande flotando sobre la barra que,
         al ampliar, ocupa la pantalla entera (los controles de la barra
         ampliada se superponen con pointer-events selectivos) -->
    <div v-show="isWeb" class="wp-stage" :class="{ 'stage-fs': expanded && isWeb }"
         :style="stageStyle" @click="onVideoClick">
      <video ref="videoEl" class="wp-video" playsinline />
    </div>

    <div class="wp-bar" :class="{ 'wp-expanded': expanded && isWeb }"
         @mousemove="expanded && isWeb && poke()">
      <!-- el fondo del minireproductor es el fanart difuminado con gradiente -->
      <template v-if="leftArt && !(expanded && isWeb)">
        <div class="wp-bg" :style="{ backgroundImage: `url(${leftArt})` }" />
        <div class="wp-bg-grad" />
      </template>

      <template v-if="!(expanded && isWeb)">
        <div class="wp-meta" :title="active ? t('play.expand') : ''"
             @click="active && toggleFs()">
          <img v-if="active && leftArt" class="wp-fanart" :src="leftArt" :alt="shownTitle">
          <div v-else class="wp-fanart wp-idle-art">
            <v-icon size="24">mdi-filmstrip-off</v-icon>
          </div>
          <div class="wp-names">
            <div class="wp-title text-truncate" :class="{ 'wp-idle-text': !active }">
              {{ active ? shownTitle : t('play.nothingPlaying') }}
            </div>
            <div v-if="active" class="wp-sub">
              <span v-if="isWeb" class="wp-chip">{{ viaLabel }}</span>
              <span v-else class="wp-chip wp-player">{{ shownSub }}</span>
              <span v-if="isWeb && webPlayer.error" class="wp-err">{{ t('play.playError') }}</span>
              <span v-else-if="playCtx.subtitle" class="wp-sec text-truncate">
                {{ playCtx.subtitle }}
              </span>
            </div>
          </div>
        </div>

        <div ref="centerEl" class="wp-center">
          <div class="wp-btns">
            <!-- pista/capítulo anterior y siguiente: de momento sin contexto
                 de cola (luego con navegación de episodios) -->
            <button class="wp-ctl" disabled :title="t('play.soon')">
              <v-icon size="22">mdi-skip-previous</v-icon>
            </button>
            <button class="wp-big" :disabled="!active"
                    :title="bigTitle" @click="bigBtn">
              <v-icon size="26">{{ bigIcon }}</v-icon>
            </button>
            <button class="wp-stop" :disabled="!active" :title="t('play.stop')" @click="stopAll()">
              <v-icon size="15">mdi-stop</v-icon>
            </button>
            <button class="wp-ctl" disabled :title="t('play.soon')">
              <v-icon size="22">mdi-skip-next</v-icon>
            </button>
          </div>
          <!-- la fila de progreso se renderiza SIEMPRE (con marcador vacío) y
               tiene altura fija: así los botones no bailan entre estados -->
          <div class="wp-progress">
            <template v-if="isWeb && webPlayer.seekable">
              <span class="wp-time">{{ fmt(webPlayer.currentTime) }}</span>
              <!-- @end (no update): en proxy cada seek reinicia la sesión
                   de transcode, lanzarlo durante el arrastre sería una locura -->
              <v-slider hide-details class="wp-seek" color="primary" :min="0" :max="webPlayer.duration" :step="1"
                        v-model="seekPos" @start="dragging = true" @end="onSeekEnd" />
              <span class="wp-time">{{ fmt(webPlayer.duration) }}</span>
            </template>
            <template v-else-if="isWeb && webPlayer.duration">
              <span class="wp-time">{{ fmt(webPlayer.currentTime) }}</span>
              <v-slider hide-details class="wp-seek" :min="0" :max="webPlayer.duration" :step="1"
                        :model-value="webPlayer.currentTime" color="grey" disabled />
              <span class="wp-time">{{ fmt(webPlayer.duration) }}</span>
            </template>
            <template v-else-if="isWeb">
              <span class="wp-live-chip">{{ webPlayer.via === 'darr' ? t('play.live') : t('play.noSeek') }}</span>
            </template>
            <template v-else-if="extNow && extDur && extPos != null && extNow.supports_seek">
              <span class="wp-time" :title="t('play.estimated')">{{ fmt(extSeekPos) }}</span>
              <button class="wp-nudge" :title="t('play.seekBack')" @click="extNudge(-30)">
                <v-icon size="17">mdi-rewind</v-icon>
              </button>
              <!-- como en Web: solo al soltar; cada seek relanza el aparato -->
              <v-slider hide-details class="wp-seek" color="primary" :min="0" :max="extDur" :step="1"
                        v-model="extSeekPos" @start="extDragging = true" @end="onExtSeekEnd" />
              <button class="wp-nudge" :title="t('play.seekFwd')" @click="extNudge(30)">
                <v-icon size="17">mdi-fast-forward</v-icon>
              </button>
              <span class="wp-time">{{ fmt(extDur) }}</span>
            </template>
            <template v-else-if="extNow && extDur && extPos != null">
              <span class="wp-time" :title="t('play.estimated')">{{ fmt(extPos) }}</span>
              <v-slider hide-details class="wp-seek" :model-value="extPos"
                        :max="extDur" disabled color="grey" />
              <span class="wp-time">{{ fmt(extDur) }}</span>
            </template>
            <template v-else>
              <span class="wp-time">0:00</span>
              <v-slider hide-details class="wp-seek" :model-value="0" :max="100" disabled />
              <span class="wp-time">0:00</span>
            </template>
          </div>
        </div>

        <div class="wp-right">
          <v-menu v-model="volD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-side" v-bind="mp" :title="t('play.volume')">
                <v-icon size="21">{{ volIcon }}</v-icon>
                <span class="wp-side-label">{{ volPct === null ? '—' : volPct + '%' }}</span>
              </button>
            </template>
            <VolumePopup :members="volMembers" :player-name="activePlayer?.name" />
          </v-menu>
          <!-- agrupación: como en MA, icono con contador entre volumen y reproductor -->
          <v-menu v-model="groupD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-side" v-bind="mp" :title="t('play.groupMembers')">
                <v-badge :content="groupCount" color="#4a4a4a" :model-value="true"
                         offset-top="-3" offset-end="-4">
                  <v-icon size="21" :color="groupCount > 1 ? 'primary' : undefined">
                    mdi-account-group-outline
                  </v-icon>
                </v-badge>
                <span class="wp-side-label" :class="{ 'text-primary': groupCount > 1 }">
                  {{ t('play.nPlayers', groupCount) }}
                </span>
              </button>
            </template>
            <GroupPopup :primary="activePlayer" @close="groupD = false" />
          </v-menu>
          <v-menu v-model="playD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-side" v-bind="mp" :title="t('play.playersTitle')">
                <v-icon size="21">{{ playerIcon(activePlayer || { kind: 'browser' }) }}</v-icon>
                <span class="wp-side-label text-truncate">{{ activePlayer?.name }}</span>
              </button>
            </template>
            <PlayersPopup @close="playD = false" />
          </v-menu>
        </div>
      </template>

      <!-- overlay de pantalla completa (Web) -->
      <template v-if="expanded && isWeb">
        <div class="wp-fs-exit" :class="{ 'fs-hidden': idle }">
          <v-btn icon variant="text" :title="t('play.collapse')" @click="toggleFs">
            <v-icon size="26">mdi-chevron-down</v-icon>
          </v-btn>
        </div>
        <div class="wp-fs-ctrls" :class="{ 'fs-hidden': idle }">
          <div v-if="webPlayer.seekable" class="wp-fs-row">
            <span class="wp-time">{{ fmt(webPlayer.currentTime) }}</span>
            <v-slider hide-details class="wp-seek" color="primary" :min="0" :max="webPlayer.duration" :step="1"
                      v-model="seekPos" @start="dragging = true" @end="onSeekEnd" />
            <span class="wp-time">{{ fmt(webPlayer.duration) }}</span>
          </div>
          <div class="wp-fs-row wp-fs-center">
            <button class="wp-ctl" disabled><v-icon size="26">mdi-skip-previous</v-icon></button>
            <button class="wp-big" :title="bigTitle" @click="bigBtn">
              <v-icon size="30">{{ bigIcon }}</v-icon>
            </button>
            <button class="wp-stop" :title="t('play.stop')" @click="stopAll()">
              <v-icon size="16">mdi-stop</v-icon>
            </button>
            <button class="wp-ctl" disabled><v-icon size="26">mdi-skip-next</v-icon></button>
          </div>
          <div class="wp-fs-row wp-fs-center">
            <v-menu v-model="fsVolD" location="top" offset="16" scrim
                    content-class="vass-blur-content" :close-on-content-click="false">
              <template #activator="{ props: mp }">
                <v-btn v-bind="mp" icon variant="text" :title="t('play.volume')">
                  <v-icon size="21">{{ volIcon }}</v-icon>
                </v-btn>
              </template>
              <VolumePopup :members="volMembers" :player-name="activePlayer?.name" />
            </v-menu>
            <!-- con grupo el chip abre el volumen (dispositivos + grupo);
                 sin grupo, el selector para mover el vídeo a otra pantalla -->
            <v-menu v-model="fsPlayD" location="top" offset="16" scrim
                    content-class="vass-blur-content" :close-on-content-click="false">
              <template #activator="{ props: mp }">
                <button class="wp-devchip" v-bind="mp">
                  <v-icon size="15">mdi-web</v-icon> {{ activePlayer?.name }}
                </button>
              </template>
              <VolumePopup v-if="groupCount > 1" :members="volMembers"
                           :player-name="activePlayer?.name" />
              <PlayersPopup v-else @close="fsPlayD = false" />
            </v-menu>
          </div>
        </div>
      </template>
    </div>

    <!-- pantalla completa para reproductores externos: «now playing» -->
    <div v-if="expanded && !isWeb && active" class="wp-full">
      <div v-if="leftArt" class="wp-full-bg" :style="{ backgroundImage: `url(${leftArt})` }" />
      <div class="wp-fs-exit">
        <v-btn icon variant="text" :title="t('play.collapse')" @click="toggleFs">
          <v-icon size="26">mdi-chevron-down</v-icon>
        </v-btn>
      </div>
      <div class="wp-full-body">
        <!-- Plex: ficha completa (póster grande + sinopsis) al estilo MA -->
        <div v-if="fullDetail" class="wp-ficha">
          <img v-if="fichaPoster" class="wp-ficha-poster" :src="fichaPoster" :alt="fichaTitle">
          <div class="wp-ficha-info">
            <div class="wp-ficha-title">{{ fichaTitle }}</div>
            <div v-if="fichaEp" class="wp-ficha-ep">{{ fichaEp }}</div>
            <div v-if="fichaMeta.length" class="wp-ficha-meta">
              <span v-for="(m, i) in fichaMeta" :key="i">{{ m }}</span>
              <span v-if="fullDetail.rating" class="wp-ficha-star">★ {{ Number(fullDetail.rating).toFixed(1) }}</span>
            </div>
            <div v-if="fullDetail.tagline" class="wp-ficha-tagline">{{ fullDetail.tagline }}</div>
            <p v-if="fullDetail.summary" class="wp-ficha-summary">{{ fullDetail.summary }}</p>
            <div v-if="playCtx.subtitle && !fullDetail.summary" class="wp-ficha-sub">{{ playCtx.subtitle }}</div>
            <div v-if="trackChips.length" class="wp-ficha-tracks">
              <span v-for="c in trackChips" :key="c" class="wp-ficha-chip">{{ c }}</span>
            </div>
            <div v-if="fichaChips.length" class="wp-ficha-links">
              <a v-for="c in fichaChips" :key="c.label" class="rating-chip"
                 :href="c.href || undefined" target="_blank" rel="noopener"
                 :title="c.label">
                <BrandIcon :brand="c.brand" :size="15" />
                <b>{{ c.score }}</b>
                <span v-if="c.sub" class="rating-sub">{{ c.sub }}</span>
              </a>
            </div>
            <div v-if="(fullDetail.cast || []).length" class="wp-ficha-cast">
              <div v-for="c in fullDetail.cast.slice(0, 8)" :key="c.name" class="wp-cast">
                <img v-if="c.thumb" :src="castThumb(c.thumb)" :alt="c.name">
                <div v-else class="wp-cast wp-cast-empty"><v-icon size="16">mdi-account</v-icon></div>
                <span class="wp-cast-name">{{ c.name }}</span>
              </div>
            </div>
          </div>
        </div>
        <!-- ficheros/TV: sin ficha, póster centrado algo mayor -->
        <template v-else>
          <img v-if="playCtx.thumb" class="wp-full-art" :src="playCtx.thumb" :alt="shownTitle">
          <div class="wp-full-title text-truncate">{{ shownTitle }}</div>
          <div class="wp-full-sub text-truncate">{{ [playCtx.subtitle, shownSub].filter(Boolean).join(' · ') }}</div>
        </template>
      </div>
      <div class="wp-fs-ctrls">
        <div v-if="extNow && extDur && extPos != null && extNow.supports_seek" class="wp-fs-row">
          <span class="wp-time" :title="t('play.estimated')">{{ fmt(extSeekPos) }}</span>
          <button class="wp-nudge" :title="t('play.seekBack')" @click="extNudge(-30)">
            <v-icon size="20">mdi-rewind</v-icon>
          </button>
          <v-slider hide-details class="wp-seek" color="primary" :min="0" :max="extDur" :step="1"
                    v-model="extSeekPos" @start="extDragging = true" @end="onExtSeekEnd" />
          <button class="wp-nudge" :title="t('play.seekFwd')" @click="extNudge(30)">
            <v-icon size="20">mdi-fast-forward</v-icon>
          </button>
          <span class="wp-time">{{ fmt(extDur) }}</span>
        </div>
        <div v-else-if="extNow && extDur && extPos != null" class="wp-fs-row">
          <span class="wp-time" :title="t('play.estimated')">{{ fmt(extPos) }}</span>
          <v-slider hide-details class="wp-seek" :model-value="extPos"
                    :max="extDur" disabled color="grey" />
          <span class="wp-time">{{ fmt(extDur) }}</span>
        </div>
        <div class="wp-fs-row wp-fs-center">
          <button class="wp-big" :title="bigTitle" @click="bigBtn">
            <v-icon size="30">{{ bigIcon }}</v-icon>
          </button>
          <button class="wp-stop" :title="t('play.stop')" @click="stopAll()">
            <v-icon size="16">mdi-stop</v-icon>
          </button>
        </div>
        <div class="wp-fs-row wp-fs-center">
          <v-menu v-model="extGroupD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-devchip" v-bind="mp" :title="t('play.groupMembers')">
                <v-icon size="15" :color="groupCount > 1 ? 'primary' : undefined">
                  mdi-account-group-outline
                </v-icon>
                <span>{{ groupCount }}</span>
              </button>
            </template>
            <GroupPopup :primary="activePlayer" @close="extGroupD = false" />
          </v-menu>
          <!-- con grupo el chip abre el volumen (dispositivos + grupo);
               sin grupo, el selector para mover el vídeo a otra pantalla -->
          <v-menu v-model="extPlayD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-devchip" v-bind="mp">
                <v-icon size="15">{{ playerIcon(activePlayer) }}</v-icon> {{ activePlayer?.name }}
              </button>
            </template>
            <VolumePopup v-if="groupCount > 1" :members="volMembers"
                         :player-name="activePlayer?.name" />
            <PlayersPopup v-else @close="extPlayD = false" />
          </v-menu>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
/* Colapsada: barra de 72px estilo MA (fanart+meta | controles+progreso | vol+player) */
.wp-bar {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 0 16px;
  height: 80px;
  background: #141414;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  /* por encima del drawer de Vuetify (1520): la barra cruza todo el ancho;
     por debajo de los popups (2000+) para que los menús anclados se vean */
  z-index: 1600;
  overflow: hidden;
}
/* Ampliada (Web): la barra se vuelve un overlay transparente de controles;
   el vídeo lo pinta el escenario a pantalla completa debajo */
.wp-expanded {
  height: 100vh;
  padding: 0;
  background: transparent;
  border-top: none;
  z-index: 1700;
  display: block;
  pointer-events: none;   /* dejar pasar los clics al vídeo… */
}
.wp-expanded .wp-fs-exit,
.wp-expanded .wp-fs-ctrls { pointer-events: auto; }   /* …salvo los controles */
/* preview grande del vídeo web flotando sobre la barra, centrado */
.wp-stage {
  position: fixed;
  left: 50%;
  transform: translateX(-50%);
  bottom: 80px;
  width: min(720px, 56vw);
  aspect-ratio: 16 / 9;
  border-radius: 12px 12px 0 0;
  overflow: hidden;
  background: #000;
  box-shadow: 0 -10px 44px rgba(0, 0, 0, 0.65), 0 0 0 1px rgba(255, 255, 255, 0.07);
  cursor: pointer;
  z-index: 1595;
}
.stage-fs {
  inset: 0;
  left: 0;
  transform: none;
  width: 100%;
  aspect-ratio: auto;
  border-radius: 0;
  box-shadow: none;
  cursor: default;
  z-index: 1690;
}
.wp-video {
  width: 100%;
  height: 100%;
  display: block;
  background: #000;
  object-fit: contain;
}
/* fanart difuminado como fondo del minireproductor, fundido a negro a la der. */
.wp-bg {
  position: absolute;
  inset: -12px;
  background-size: cover;
  background-position: center 35%;
  filter: blur(16px) brightness(0.5) saturate(1.15);
}
.wp-bg-grad {
  position: absolute;
  inset: 0;
  background: linear-gradient(90deg, rgba(16, 16, 16, 0.35), rgba(16, 16, 16, 0.82) 45%, rgba(14, 14, 14, 0.96));
}
.wp-meta, .wp-center, .wp-right { position: relative; z-index: 1; }
.wp-meta { display: flex; align-items: center; gap: 12px; min-width: 0; max-width: 30vw; cursor: pointer; }
.wp-fanart {
  width: 104px;
  height: 58px;
  flex: none;
  object-fit: cover;
  border-radius: 6px;
  background: #000;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.55);
}
.wp-idle-art {
  display: flex;
  align-items: center;
  justify-content: center;
  color: #5a5a5a;
  background: rgba(255, 255, 255, 0.04);
  box-shadow: none;
}
.wp-idle-text { color: #8a8a8a; }
.wp-names { min-width: 0; }
.wp-title { font-size: 13.5px; }
.wp-sub { display: flex; gap: 8px; align-items: center; font-size: 11.5px; }
.wp-sec { color: #c4c4c4; min-width: 0; }
.wp-chip {
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.4px;
  color: #9ecbff;
  border: 1px solid rgba(158, 203, 255, 0.35);
  border-radius: 4px;
  padding: 1px 6px;
}
.wp-player { color: #8fd19e; border-color: rgba(143, 209, 158, 0.35); }
.wp-err { color: #e57373; }

/* centro: botones arriba, progreso debajo (como MA). Centrado a PANTALLA
   (no al hueco restante), igual que los controles de pantalla completa */
.wp-center {
  position: absolute;
  left: 50%;
  transform: translateX(-50%);
  width: min(680px, 52vw);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0;
  min-width: 0;
}
.wp-btns { display: flex; align-items: center; gap: 22px; }
.wp-progress { display: flex; align-items: center; gap: 10px; width: 100%; max-width: 640px; height: 30px; }
.wp-progress:has(.wp-live-chip) { justify-content: center; }
.wp-seek { flex: 1; }
/* el slider de Vuetify trae min-height 32 + relleno extra: compactarlo para
   que botones+progreso quepan en los 80px de barra sin recortarse */
.wp-progress :deep(.v-input--slider),
.wp-fs-row :deep(.v-input--slider) { height: 26px; min-height: 26px; }
.wp-progress :deep(.v-input__control),
.wp-fs-row :deep(.v-input__control) { min-height: 26px; }
.wp-time { font-size: 11.5px; color: #a0a0a0; white-space: nowrap; min-width: 38px; text-align: center; }
.wp-live-chip {
  font-size: 10.5px;
  color: #ff8a80;
  border: 1px solid rgba(255, 138, 128, 0.4);
  border-radius: 4px;
  padding: 1px 8px;
  letter-spacing: 1px;
}

/* play grande redondo claro con icono oscuro (imagen MA) */
.wp-big {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  border: none;
  background: #e8e8e8;
  color: #101010;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background-color 0.15s;
}
.wp-big:hover:not(:disabled) { background: #fff; }
.wp-big:disabled { opacity: 0.35; cursor: default; }
/* stop: redondo pero de contorno, más pequeño que el play */
.wp-stop {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 1.5px solid rgba(255, 255, 255, 0.45);
  background: transparent;
  color: #e0e0e0;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: border-color 0.15s, background-color 0.15s;
}
.wp-stop:hover:not(:disabled) { border-color: #fff; background: rgba(255, 255, 255, 0.08); }
.wp-stop:disabled { opacity: 0.3; cursor: default; }
.wp-ctl {
  background: none;
  border: none;
  color: #e0e0e0;
  cursor: pointer;
  display: flex;
  padding: 6px;
  border-radius: 50%;
}
/* ±30 s junto a la barra de seek externa: más discreto que los skips */
.wp-nudge {
  background: none;
  border: none;
  color: #bdbdbd;
  cursor: pointer;
  display: flex;
  align-items: center;
  padding: 2px;
  border-radius: 50%;
}
.wp-nudge:hover { color: #fff; background: rgba(255, 255, 255, 0.08); }
.wp-ctl:hover:not(:disabled) { background: rgba(255, 255, 255, 0.1); }
.wp-ctl:disabled { color: #5a5a5a; cursor: default; }

/* derecha: icono + mini-etiqueta debajo (70% / nombre de sala). margin-auto porque
   el centro ahora está en absolute y ya no empuja desde el flujo flex */
.wp-right { display: flex; align-items: center; gap: 4px; margin-left: auto; }
.wp-side {
  background: none;
  border: none;
  color: #e0e0e0;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 6px 10px;
  border-radius: 8px;
  max-width: 96px;
}
.wp-side:hover { background: rgba(255, 255, 255, 0.08); }
.wp-side-label {
  font-size: 10px;
  color: #a0a0a0;
  max-width: 84px;
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* --- overlay de pantalla completa --- */
.wp-fs-exit { position: absolute; top: 10px; left: 10px; z-index: 2; }
.wp-fs-ctrls {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 2;
  padding: 60px 40px 20px;
  background: linear-gradient(to top, rgba(0, 0, 0, 0.8), rgba(0, 0, 0, 0.35) 55%, transparent);
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition: opacity 0.35s;
}
.fs-hidden { opacity: 0; pointer-events: none; }
.wp-fs-row { display: flex; align-items: center; gap: 16px; }
.wp-fs-center { justify-content: center; gap: 34px; }
.wp-devchip {
  background: rgba(255, 255, 255, 0.12);
  border: none;
  color: #fff;
  border-radius: 8px;
  padding: 5px 12px;
  font-size: 12.5px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}
.wp-devchip:hover { background: rgba(255, 255, 255, 0.2); }

/* --- now playing externo a pantalla completa --- */
.wp-full {
  position: fixed;
  inset: 0;
  z-index: 1700;
  background: #101010;
  display: flex;
  flex-direction: column;
}
.wp-full-bg {
  position: absolute;
  inset: -60px;
  background-size: cover;
  background-position: center;
  filter: blur(70px) brightness(0.45);
  transform: scale(1.15);
}
.wp-full-body {
  position: relative;
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding: 40px;
  min-width: 0;
}
.wp-full-art {
  width: min(420px, 55vw);
  aspect-ratio: 1;
  object-fit: cover;
  border-radius: 12px;
  box-shadow: 0 12px 48px rgba(0, 0, 0, 0.6);
}
.wp-full-title { font-size: 24px; font-weight: 600; max-width: 80vw; }
.wp-full-sub { font-size: 15px; color: #b8b8b8; max-width: 80vw; }

/* ficha «now playing» externo: póster alto + info a la izquierda (MA-style) */
.wp-ficha {
  display: flex;
  align-items: center;
  gap: 44px;
  max-width: 1080px;
  padding: 0 40px;
}
.wp-ficha-poster {
  height: min(68vh, 560px);
  aspect-ratio: 2 / 3;
  object-fit: cover;
  border-radius: 14px;
  box-shadow: 0 18px 64px rgba(0, 0, 0, 0.7);
  flex: none;
}
.wp-ficha-info {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  max-width: 560px;
  max-height: 82vh;
  overflow-y: auto;
  text-align: left;
  padding-right: 6px;
}
.wp-ficha-title { font-size: 30px; font-weight: 700; line-height: 1.15; }
.wp-ficha-ep { font-size: 16px; color: #cfcfcf; }
.wp-ficha-meta { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; font-size: 14px; color: #b0b0b0; }
.wp-ficha-meta > span + span::before { content: '·'; margin-right: 10px; color: #6a6a6a; }
.wp-ficha-star { color: #ffd54f; }
.wp-ficha-tagline { font-style: italic; color: #cfcfcf; font-size: 14.5px; }
.wp-ficha-summary {
  margin: 0;
  font-size: 14.5px;
  line-height: 1.55;
  color: #c4c4c4;
  max-height: 34vh;
  overflow-y: auto;
  padding-right: 6px;
}
.wp-ficha-sub { font-size: 13px; color: #8a8a8a; }
.wp-ficha-tracks { display: flex; gap: 8px; flex-wrap: wrap; }
.wp-ficha-chip {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.5px;
  color: #9ecbff;
  border: 1px solid rgba(158, 203, 255, 0.35);
  border-radius: 4px;
  padding: 2px 8px;
}
.wp-ficha-links { display: flex; gap: 12px; flex-wrap: wrap; }
.rating-chip {
  display: inline-flex; align-items: center; gap: 6px;
  background: rgba(0, 0, 0, 0.45); border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 8px; padding: 4px 10px; font-size: 13px;
  color: inherit; text-decoration: none;
}
a.rating-chip:hover { border-color: #03a9f4; color: #fff; }
.rating-chip b { font-size: 14px; }
.rating-sub { color: #a0a0a0; font-size: 11.5px; }
.wp-ficha-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #cfcfcf;
  font-size: 13px;
  text-decoration: none;
  border: 1px solid rgba(255, 255, 255, 0.2);
  border-radius: 6px;
  padding: 4px 10px;
}
.wp-ficha-link:hover { background: rgba(255, 255, 255, 0.08); color: #fff; }
.wp-ficha-cast { display: flex; gap: 14px; flex-wrap: wrap; margin-top: 2px; }
.wp-cast {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  width: 58px;
}
.wp-cast img, .wp-cast-empty {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  object-fit: cover;
  background: rgba(255, 255, 255, 0.08);
  display: flex;
  align-items: center;
  justify-content: center;
  color: #777;
}
.wp-cast-name {
  font-size: 10px;
  color: #9a9a9a;
  text-align: center;
  line-height: 1.2;
  max-height: 24px;
  overflow: hidden;
}

/* ── móvil: minireproductor compacto — sin fanart ni etiquetas laterales,
   la barra de progreso manda y los controles se reducen a iconos ── */
@media (max-width: 959px) {
  .wp-bar { height: 64px; gap: 10px; padding: 0 10px; bottom: 56px; }
  .wp-stage { bottom: 120px; width: 100vw; border-radius: 0; }
  .wp-stage.stage-fs { bottom: 0; }
  .wp-fanart { display: none; }
  .wp-meta { max-width: 40vw; gap: 8px; }
  .wp-side-label { display: none; }
  .wp-side { width: 40px; }
  .wp-ctl { display: none; }          /* sin cola: los skips sobran */
  .wp-center { flex: 1; min-width: 0; }
  .wp-progress { max-width: none; }
  .wp-time { min-width: 34px; font-size: 10.5px; }
  .wp-full-art { max-width: 82vw; }
}
</style>
