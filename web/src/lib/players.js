// Estado compartido de reproductores: lista + "reproduciendo ahora" (polling).
import { reactive, ref } from 'vue'
import { api } from './api'
import { playWeb, stopWeb } from './webplayer'
import { browserCaps } from './caps'
import { i18n } from '../i18n'

export const players = ref([])
export const nowPlaying = ref([])
let timer = null

// Contexto de la última reproducción lanzada desde este navegador: el target
// (para poder cambiarla de reproductor) + metadatos para la barra (título,
// línea secundaria, póster). Persistido: sobrevive a recargas de página.
export const playCtx = reactive(JSON.parse(localStorage.getItem('va-playctx') || 'null')
  || { target: null, title: '', subtitle: '', thumb: '', art: '', audio: '', subs: '', playerId: null, duration: 0 })
function saveCtx() {
  try { localStorage.setItem('va-playctx', JSON.stringify(playCtx)) } catch { /* lleno */ }
}

export async function refreshPlayers() {
  try { players.value = await api.get('/api/players') } catch { players.value = [] }
}

export async function createPlayer(payload) {
  const p = await api.post('/api/players', payload)
  players.value = [...players.value, p]
  return p
}

export async function updatePlayer(id, patch) {
  const p = await api.put(`/api/players/${id}`, patch)
  const i = players.value.findIndex((x) => x.id === id)
  if (i >= 0) players.value[i] = p
  return p
}

export async function removePlayer(id) {
  await api.delete(`/api/players/${id}`)
  players.value = players.value.filter((x) => x.id !== id)
}

// icono según tipo: pantalla suelta, grupo de pantallas, o esta pestaña
export function playerIcon(p) {
  if (!p) return 'mdi-television'
  return p.kind === 'browser' ? 'mdi-web'
    : p.kind === 'group' ? 'mdi-television-classic'
    : 'mdi-television'
}

export async function refreshNow() {
  try {
    const list = await api.get('/api/play/now')
    // sellamos cuándo llegó: la barra interpola la posición desde ahí (el
    // servidor solo puede contar entre sondeos; el navegador, en vivo)
    const ts = Date.now()
    for (const n of list) n._posTs = ts
    nowPlaying.value = list
  } catch { nowPlaying.value = [] }
}

export function startNowPolling() {
  if (timer) return
  refreshPlayers()
  refreshNow()
  timer = setInterval(refreshNow, 5000)
}

// el reproductor por defecto es el de la propia pestaña (como MA)
export function defaultPlayer() {
  return players.value.find((p) => p.kind === 'browser') || players.value[0] || null
}

export async function playOn(playerId, target, audio = '', subs = '', meta = {}) {
  const r = await api.post('/api/play',
    { player_id: playerId, target, audio, subs, caps: browserCaps() })
  if (r.browser) playWeb(r.url, r.title, r.via, r.duration, r.cacheKey || '')
  else stopWeb()   // cambiar a un reproductor externo para el vídeo de esta pestaña
  playCtx.target = target
  playCtx.audio = audio
  playCtx.subs = subs
  playCtx.duration = r.duration || 0
  playCtx.playerId = playerId
  playCtx.title = meta.title || r.title || ''
  playCtx.subtitle = meta.subtitle || ''
  playCtx.thumb = meta.thumb || ''
  playCtx.art = meta.art || ''
  saveCtx()
  if (r.subsPending) {
    // los subs pedidos se están extrayendo: esta vez irán sin ellos
    window.dispatchEvent(new CustomEvent('va:toast', {
      detail: i18n.global.t('play.subsPending'),
    }))
  }
  // en grupos, si algún miembro no respondió el resto sí lo hicieron: avisar
  if (r.errors?.length) {
    window.dispatchEvent(new CustomEvent('va:toast', {
      detail: i18n.global.t('play.groupPartial', { errors: r.errors.join('; ') }),
    }))
  }
  return r
}

// reproducir el último target en otro reproductor (la hoja «Reproductores»)
export function switchTo(playerId) {
  if (!playCtx.target) return Promise.reject(new Error('nada que reproducir'))
  return playOn(playerId, playCtx.target, playCtx.audio, playCtx.subs,
    { title: playCtx.title, subtitle: playCtx.subtitle, thumb: playCtx.thumb })
}

// cambiar el destino por defecto sin reproducir nada (agrupar desde la barra)
export function setActivePlayer(id) {
  playCtx.playerId = id
  saveCtx()
}

export async function stopOn(playerId) {
  const p = players.value.find((x) => x.id === playerId)
  if (p?.kind === 'browser') stopWeb()
  markState(playerId, 'idle')
  try { return await api.post('/api/play/stop', { player_id: playerId }) }
  finally { refreshNow() }
}

// La acción de HA es casi instantánea, pero el icono salía del polling de
// now_playing (5 s): parece que va lenta. Cambiamos el estado local al pulsar
// (optimista) y el sondeo de fondo solo corrige la verdad.
function markState(playerId, state) {
  const n = nowPlaying.value.find((x) => x.id === playerId)
  if (!n) return
  // al congelar (pausa/stop), la posición queda en el punto interpolado
  // actual, no en el del último sondeo: si no, la barra saltaría hacia atrás
  if (n.position != null && n.playing) {
    n.position = Math.round(n.position + (Date.now() - (n._posTs || Date.now())) / 1000)
  }
  n._posTs = Date.now()
  n.state = state
  n.playing = state === 'playing'
  n.paused = state === 'paused'
}

export async function pauseOn(playerId) {
  markState(playerId, 'paused')
  try { return await api.post('/api/play/pause', { player_id: playerId }) }
  finally { refreshNow() }
}

export async function resumeOn(playerId) {
  markState(playerId, 'playing')
  try { return await api.post('/api/play/resume', { player_id: playerId }) }
  finally { refreshNow() }
}

export async function setVolOn(playerId, level) {
  return api.post('/api/play/volume', { player_id: playerId, level })
}
