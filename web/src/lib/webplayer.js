// Reproductor web integrado (el «Web» de la lista de reproductores, estilo MA).
// Estado reactivo + un <video> que monta WebPlayerBar. El TS del proxy y de
// Dispatcharr va por mpegts.js (MSE, modo directo); lo demás, <video> nativo.
import { reactive } from 'vue'
import mpegts from 'mpegts.js'

export const webPlayer = reactive({
  active: false,       // hay algo cargado (la barra se muestra)
  playing: false,
  title: '',
  via: '',             // direct | proxy | file | darr
  url: '',
  seekable: false,     // falso en directo (TS sin duración)
  duration: 0,         // segundos
  currentTime: 0,
  volume: Number(localStorage.getItem('va-webvolume') ?? 0.8),
  muted: false,
  error: '',
})

let video = null
let tsPlayer = null    // instancia mpegts.js cuando vamos en modo TS
let cacheTimer = null  // polling del remux en background
let startAt = 0        // segundos del metraje donde arranca el stream en vivo

export function attachVideo(el) {
  video = el
  if (!video) return
  video.volume = webPlayer.volume
  video.muted = webPlayer.muted
  const sync = () => {
    // en proxy el TS arranca siempre en ~0: la posición real es startAt + t
    const t = video.currentTime || 0
    webPlayer.currentTime = webPlayer.via === 'proxy' ? startAt + t : t
    const d = Number.isFinite(video.duration) ? video.duration : 0
    if (d > 0) {
      webPlayer.duration = d
      webPlayer.seekable = true
    }
    // sin duración del elemento (directo/remux): conservamos la de metadatos
  }
  video.addEventListener('timeupdate', sync)
  video.addEventListener('durationchange', sync)
  video.addEventListener('loadedmetadata', sync)
  video.addEventListener('ended', () => { webPlayer.playing = false })
  video.addEventListener('pause', () => { webPlayer.playing = false })
  video.addEventListener('play', () => { webPlayer.playing = true })
  video.addEventListener('error', () => { webPlayer.error = 'video' })
}

function destroyTs() {
  if (!tsPlayer) return
  try { tsPlayer.pause(); tsPlayer.unload(); tsPlayer.detachMediaElement(); tsPlayer.destroy() } catch { /* ya muerto */ }
  tsPlayer = null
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
      const t = video.currentTime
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

function createTs(url, autoplay = true) {
  // sin liveBufferLatencyChasing: con streams a ráfagas (Dispatcharr)
  // perseguir el borde del directo provoca microcortes y saltos
  tsPlayer = mpegts.createPlayer(
    { type: 'mpegts', isLive: true, url },
    { enableWorker: true, lazyLoadMaxDuration: 60 })
  tsPlayer.on(mpegts.Events.ERROR, () => { webPlayer.error = 'ts' })
  tsPlayer.attachMediaElement(video)
  tsPlayer.load()
  if (autoplay) tsPlayer.play()
}

export function playWeb(url, title, via, duration = 0, cacheKey = '') {
  stopWeb()
  webPlayer.active = true
  webPlayer.title = title
  webPlayer.via = via
  webPlayer.url = url
  webPlayer.error = ''
  webPlayer.currentTime = 0
  webPlayer.duration = duration || 0
  // el TS del proxy es "directo" para el navegador, pero sabemos la duración
  // por metadatos: seek = reiniciar la sesión en el punto pedido (como Plex)
  webPlayer.seekable = via === 'proxy' && duration > 0
  if (cacheKey) watchCache(cacheKey)
  if (!video) return
  const isTs = via === 'proxy' || via === 'darr'
  if (isTs && mpegts.isSupported()) {
    createTs(url)
  } else {
    video.src = url
    video.play().catch(() => { /* autoplay bloqueado: el usuario pulsa play */ })
  }
  // webPlayer.playing lo fijará el evento 'play' del elemento
}

export function stopWeb() {
  destroyTs()
  stopCacheWatch()
  if (video) { video.removeAttribute('src'); video.load() }
  startAt = 0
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

export function seekTo(sec) {
  if (!video || !webPlayer.seekable) return
  if (webPlayer.via === 'proxy' && tsPlayer) {
    // stream en vivo: no se puede scrapear, se reinicia la sesión en el
    // punto pedido (-ss en la entrada de ffmpeg). Un pelín de corte, igual
    // que hace Plex con sus transcodificaciones
    const wasPlaying = !video.paused
    destroyTs()
    startAt = sec
    webPlayer.currentTime = sec
    createTs(`${webPlayer.url}&start=${sec.toFixed(1)}`, wasPlaying)
    return
  }
  video.currentTime = sec
}

export function setVolume(v) {
  webPlayer.volume = v
  localStorage.setItem('va-webvolume', String(v))
  if (video) { video.volume = v; video.muted = v === 0; webPlayer.muted = v === 0 }
}

export function toggleMute() {
  webPlayer.muted = !webPlayer.muted
  if (video) video.muted = webPlayer.muted
}
