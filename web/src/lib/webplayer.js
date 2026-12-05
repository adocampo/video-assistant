// Reproductor web integrado (el «Web» de la lista de reproductores, estilo MA).
// Estado reactivo + un <video> que monta PlayerBar. El TS del proxy y de
// Dispatcharr va por mpegts.js (MSE, modo directo); el HLS de los plugins por
// hls.js; lo demás, <video> nativo.
import { reactive } from 'vue'
import mpegts from 'mpegts.js'
import Hls from 'hls.js'
import { api } from './api'

export const webPlayer = reactive({
  active: false,       // hay algo cargado (la barra se muestra)
  playing: false,
  title: '',
  via: '',             // direct | proxy | file | darr
  url: '',
  seekable: false,     // falso en directo (TS sin duración)
  duration: 0,         // segundos
  currentTime: 0,
  volume: Number(localStorage.getItem('vass-webvolume') ?? 0.8),
  muted: false,
  error: '',
})

let video = null
let tsPlayer = null    // instancia mpegts.js cuando vamos en modo TS
let hlsPlayer = null   // instancia hls.js cuando el stream es M3U8 (plugins)
let cacheTimer = null  // polling del remux en background
let startAt = 0        // segundos del metraje donde arranca el stream en vivo
let liveStream = false // stream vivo (proxy o fichero normalizado): seek = re-lanzar
let pendingSeek = 0    // arranque reanudado en fichero nativo: se aplica al metadata

// mpegts llama a media.play() sin capturar: si un seek/stop llega antes de que
// resuelva, el navegador lanza AbortError («play interrupted by pause»). Es
// benigno (la siguiente reproducción manda), lo tragamos aquí de forma global.
if (typeof window !== 'undefined') {
  window.addEventListener('unhandledrejection', (e) => {
    if (e.reason?.name === 'AbortError') e.preventDefault()
  })
}

export function attachVideo(el) {
  video = el
  if (!video) return
  video.volume = webPlayer.volume
  video.muted = webPlayer.muted
  const evDbg = (e) => { if (webPlayer.via === 'darr') dbg(`vid:${e?.type ?? '?'}`, bufState()) }
  for (const ev of ['waiting', 'stalled', 'playing', 'canplay', 'canplaythrough', 'suspend'])
    video.addEventListener(ev, evDbg)
  const sync = () => {
    // en streams vivos (proxy, fichero normalizado) el elemento arranca
    // siempre en ~0: la posición real es startAt + t
    const t = video.currentTime || 0
    webPlayer.currentTime = liveStream ? startAt + t : t
    const d = Number.isFinite(video.duration) ? video.duration : 0
    if (d > 0) {
      webPlayer.duration = d
      webPlayer.seekable = true
    }
    // sin duración del elemento (directo/remux): conservamos la de metadatos
  }
  video.addEventListener('timeupdate', sync)
  video.addEventListener('durationchange', sync)
  video.addEventListener('loadedmetadata', () => {
    sync()
    if (pendingSeek) {
      try { video.currentTime = pendingSeek } catch { /* sin duration aún */ }
      pendingSeek = 0
    }
  })
  video.addEventListener('ended', () => { webPlayer.playing = false })
  video.addEventListener('pause', () => { webPlayer.playing = false })
  video.addEventListener('play', () => { webPlayer.playing = true })
  video.addEventListener('error', () => { webPlayer.error = 'video' })
}

function destroyTs() {
  stopStallWatch()
  if (!tsPlayer) return
  try { tsPlayer.pause(); tsPlayer.unload(); tsPlayer.detachMediaElement(); tsPlayer.destroy() } catch { /* ya muerto */ }
  tsPlayer = null
}

function destroyHls() {
  if (!hlsPlayer) return
  try { hlsPlayer.destroy() } catch { /* ya muerto */ }
  hlsPlayer = null
}

// HLS de plugins (RTVE y compañía): hls.js salvo en Safari, que lo digiere
// nativo. Los segmentos ya vienen apuntando al relay de VASS (cabeceras fuera).
function createHls(url) {
  if (Hls.isSupported()) {
    hlsPlayer = new Hls({ lowLatencyMode: false, backBufferLength: 90 })
    const me = hlsPlayer
    hlsPlayer.on(Hls.Events.ERROR, (_e, data) => {
      if (me !== hlsPlayer || !data?.fatal) return
      if (data.type === Hls.ErrorTypes.NETWORK_ERROR) hlsPlayer.startLoad()
      else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) hlsPlayer.recoverMediaError()
      else webPlayer.error = 'hls'
    })
    hlsPlayer.attachMedia(video)
    hlsPlayer.on(Hls.Events.MANIFEST_PARSED, () =>
      video.play().catch(() => { /* autoplay bloqueado: que pulse el usuario */ }))
    hlsPlayer.loadSource(url)
  } else {
    video.src = url
    video.play().catch(() => { /* autoplay bloqueado */ })
  }
}

function stopCacheWatch() {
  if (cacheTimer) { clearInterval(cacheTimer); cacheTimer = null }
}

// El backend remuxea en background; cuando el MP4 con moov al frente está,
// saltamos a él (con Range → avance rápido) sin perder el punto ni el play.
function watchCache(key) {
  stopCacheWatch()
  cacheTimer = setInterval(async () => {
    try {
      const r = await fetch(`/play/cached/${key}`, { headers: { Range: 'bytes=0-0' } })
      if (r.status !== 200 && r.status !== 206) return
      stopCacheWatch()
      if (!video || !webPlayer.active) return
      // en streams vivos el elemento va contados desde startAt: el fichero
      // completo que entra ahora se seeka desde la posición real
      const t = (liveStream ? startAt : 0) + video.currentTime
      const wasPlaying = !video.paused
      destroyTs()
      video.src = `/play/cached/${key}`
      video.addEventListener('loadedmetadata', () => {
        video.currentTime = t
        if (wasPlaying) video.play().catch(() => {})
      }, { once: true })
      video.load()
    } catch { /* servidor caído o corte: seguimos con el streaming */ }
  }, 5000)
}

let tsUrl = ''
let tsRetried = false
let stallTimer = null    // watchdog de congelación del directo
let stallSeen = -1
let stallStrikes = 0
let stallRebuilds = 0
let hbTick = 0

function stopStallWatch() {
  if (stallTimer) { clearInterval(stallTimer); stallTimer = null }
}

// baliza de diagnóstico: el servidor apunta en su log lo que ve el navegador
// (así no dependemos de que el usuario abra la consola)
function dbg(ev, extra = {}) {
  try { api.post('/api/debug/webplayer',
                  { ev, now: new Date().toISOString().slice(11, 23), ...extra })
          .catch(() => {}) } catch { /* sin sesión */ }
}

function bufState() {
  if (!video || !video.buffered.length) return { bufEnd: -1 }
  const t = video.currentTime || 0
  let end = 0
  for (let i = 0; i < video.buffered.length; i++)
    end = Math.max(end, video.buffered.end(i))
  return { t: +t.toFixed(1), bufEnd: +end.toFixed(1), ahead: +(end - t).toFixed(1),
           rs: video.readyState, paused: !!video.paused }
}

// mpegts.js a veces se atasca en TS directo y no avisa: el transmuxer (más
// con worker) deja de volcar a MSE y la imagen se queda helada con la
// conexión viva. Si habiendo datos y reproducción en marcha el reloj no
// avanza ~6 s, se reconstruye el player: la nueva entrada cae en un
// keyframe y engancha. Tras varias reconstrucciones se declara el error.
function startStallWatch() {
  stopStallWatch()
  stallSeen = -1
  stallStrikes = 0
  stallTimer = setInterval(() => {
    hbTick = (hbTick + 1) % 3
    if (hbTick === 0 && tsPlayer && video && video.readyState >= 2)
      dbg('hb', bufState())   // latido: deja ver cuándo deja de crecer el buffer
    if (!video || !tsPlayer || video.paused || video.ended
        || video.readyState < 2 || !video.buffered.length) {
      stallSeen = -1
      stallStrikes = 0
      return
    }
    const t = video.currentTime || 0
    if (stallSeen >= 0 && t < stallSeen + 0.5) {
      stallStrikes++
      if (stallStrikes === 1) dbg('stall', bufState())
      if (stallStrikes < 3) return
      if (++stallRebuilds > 4) {
        webPlayer.error = 'ts'; dbg('stall-giveup', bufState())
        stopStallWatch()
        return
      }
      stallStrikes = 0
      console.warn('[vass] directo congelado: reconstruyendo player',
                   { rebuild: stallRebuilds, t: t.toFixed(1) })
      dbg('rebuild', { ...bufState(), rebuild: stallRebuilds })
      destroyTs()          // también apaga este timer
      createTs(tsUrl, true)
      return
    }
    stallStrikes = 0
    stallSeen = t
  }, 2000)
}

function createTs(url, autoplay = true) {
  tsUrl = url
  // sin liveBufferLatencyChasing: con streams a ráfagas (Dispatcharr)
  // perseguir el borde del directo provoca microcortes y saltos
  tsPlayer = mpegts.createPlayer(
    { type: 'mpegts', isLive: true, url },
    // enableWorker:false: el transmuxer en worker se atasca en silencio en
    // algún navegador (Safari sobre todo) y la imagen se hiela sin ERROR;
    // a 2 Mbps la main thread va sobrada. liveSync:false: Dispatcharr entrega
    // el TS a ráfagas de 1-1.5 s y liveSync (por defecto ON) persigue el borde
    // del directo acelerando/frenando el reloj — con el borde saltando a
    // tirones el player se atasca (misma familia que liveBufferLatencyChasing,
    // que ya venía OFF por lo mismo)
    { enableWorker: false, lazyLoadMaxDuration: 60, fixAudioTimestampGap: true,
      liveSync: false })
  const me = tsPlayer
  tsPlayer.on(mpegts.Events.ERROR, () => {
    // un player abortado por un seek nuevo también lanza NetworkError al
    // morir su fetch: si ya no es el actual, ignorarlo (si no, la barra
    // muestra «playback error» en cuanto saltas durante una carga)
    if (me !== tsPlayer) return
    dbg('ts-error', bufState())
    if (!tsRetried) {
      // el primer intento puede caer por una carrera con la sesión anterior
      // (ffmpeg recién matado en el server o probe lento): uno de reintento
      // casi siempre entra sin molestar al usuario
      tsRetried = true
      setTimeout(() => {
        if (me !== tsPlayer) return   // mientras tanto llegó otro seek/stop
        destroyTs()
        createTs(tsUrl, true)
      }, 1200)
      return
    }
    webPlayer.error = 'ts'
  })
  tsPlayer.attachMediaElement(video)
  tsPlayer.load()
  if (autoplay) tsPlayer.play()
  startStallWatch()
}

export function playWeb(url, title, via, duration = 0, cacheKey = '', start = 0) {
  stopWeb()
  webPlayer.active = true
  webPlayer.title = title
  webPlayer.via = via
  webPlayer.url = url
  webPlayer.error = ''
  webPlayer.currentTime = 0
  webPlayer.duration = duration || 0
  tsRetried = false
  stallRebuilds = 0
  dbg('start', { via, url: url.slice(0, 140) })
  // el TS del proxy y el fMP4 normalizado de /files/ son "directos" para el
  // navegador pero viven en vivo: seek = reiniciar el stream en el punto
  // pedido (start= en el servidor). Los ficheros crudos se seekan nativos
  liveStream = via === 'proxy' || (via === 'file' && url.includes('stream='))
    || (via === 'darrvod' && url.includes('oven=1'))   // VOD re-codificado
  webPlayer.seekable = liveStream && duration > 0
  // arranque reanudado: en vivo se corta en el servidor (la URL base queda
  // limpia para los seeks siguientes); en nativo, salto al tener metadatos
  let src = url
  if (start > 0) {
    if (liveStream) {
      startAt = start
      webPlayer.currentTime = start
      src = url + (url.includes('?') ? '&' : '?') + 'start=' + Math.round(start)
    } else {
      pendingSeek = start
      webPlayer.currentTime = start
    }
  }
  if (cacheKey) watchCache(cacheKey)
  if (!video) return
  const isTs = via === 'proxy' || via === 'darr'
  const isHls = src.includes('.m3u8') || src.includes('fmt=m3u8')
  if (isTs && mpegts.isSupported()) {
    createTs(src)
  } else if (isHls) {
    createHls(src)
  } else {
    video.src = src
    video.play().catch(() => { /* autoplay bloqueado: el usuario pulsa play */ })
  }
  // webPlayer.playing lo fijará el evento 'play' del elemento
}

let subTrack = null
export function setSubTrack(url) {
  // WebVTT lateral para el <video>: las VS incrustadas en el MKV de un VOD
  // de Dispatcharr Chrome las ignora; un <track> y asunto arreglado.
  if (subTrack) { subTrack.remove(); subTrack = null }
  if (!video || !url) return
  subTrack = document.createElement('track')
  subTrack.kind = 'subtitles'
  subTrack.srclang = 'es'
  subTrack.label = 'VASS'
  subTrack.default = true
  video.appendChild(subTrack)
  subTrack.src = url
  const t = video.textTracks[video.textTracks.length - 1]
  if (t) t.mode = 'showing'
}

export function stopWeb() {
  clearTimeout(seekT)
  destroyTs()
  destroyHls()
  stopCacheWatch()
  setSubTrack('')
  if (video) { video.removeAttribute('src'); video.load() }
  startAt = 0
  pendingSeek = 0
  liveStream = false
  webPlayer.active = false
  webPlayer.playing = false
  webPlayer.title = ''
  webPlayer.url = ''
  webPlayer.error = ''
  webPlayer.seekable = false
}

export function togglePlay() {
  if (!video) return
  if (video.paused) video.play().catch(() => {})
  else video.pause()
}

let seekT = null
export function seekTo(sec) {
  if (!video || !webPlayer.seekable) return
  if (liveStream) {
    // stream en vivo: no se puede scrapear, se relanza en el punto pedido
    // (-ss en la entrada de ffmpeg). Un pelín de corte, igual que hace Plex
    // con sus transcodificaciones
    webPlayer.currentTime = sec
    webPlayer.error = ''   // un salto nuevo borra el error del intento viejo
    tsRetried = false      // y concede un reintento nuevo a esta sesión
    // coalescer: si llegan varios seeks seguidos (flechas, slider nervioso)
    // solo relanzamos una vez, y damos tiempo al destroy() anterior a
    // desmontar del todo el MSE antes de re-adjuntar el reproductor nuevo
    clearTimeout(seekT)
    const target = sec
    seekT = setTimeout(() => {
      const wasPlaying = !video.paused
      startAt = target
      if (webPlayer.via === 'proxy') {
        destroyTs()
        setTimeout(() => createTs(`${webPlayer.url}&start=${target.toFixed(1)}`, wasPlaying), 80)
      } else {
        // fichero normalizado: el endpoint corta con -ss donde le digas
        const base = webPlayer.url.replace(/[&?]start=[^&]*/, '')
        video.src = `${base}&start=${target.toFixed(1)}`
        video.load()
        if (wasPlaying) video.play().catch(() => {})
      }
    }, 100)
    return
  }
  video.currentTime = sec
}

export function setVolume(v) {
  webPlayer.volume = v
  localStorage.setItem('vass-webvolume', String(v))
  if (video) { video.volume = v; video.muted = v === 0; webPlayer.muted = v === 0 }
}

export function toggleMute() {
  webPlayer.muted = !webPlayer.muted
  if (video) video.muted = webPlayer.muted
}
