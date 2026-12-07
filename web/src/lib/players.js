// Estado compartido de reproductores: lista + "reproduciendo ahora" (polling).
import { reactive, ref, watch } from 'vue'
import { api } from './api'
import { playWeb, stopWeb, setSubTrack, webPlayer } from './webplayer'
import { browserCaps } from './caps'
import { i18n } from '../i18n'
import { reportWatch, resumeAt } from './watch'
import { startTask, endTask } from './tasks'

export const players = ref([])
export const nowPlaying = ref([])
let timer = null

// Contexto de la última reproducción lanzada desde este navegador: el target
// (para poder cambiarla de reproductor) + metadatos para la barra (título,
// línea secundaria, póster). Persistido: sobrevive a recargas de página.
export const playCtx = reactive(JSON.parse(localStorage.getItem('vass-playctx') || 'null')
  || { target: null, title: '', subtitle: '', thumb: '', art: '', audio: '', subs: '', playerId: null, duration: 0, meta: null })
if (playCtx.meta === undefined) playCtx.meta = null
if (playCtx.itemKey === undefined) playCtx.itemKey = ''
if (playCtx.watchKind === undefined) playCtx.watchKind = ''
// agrupación efímera de la barra (como MA): reproductores extra que mandamos
// juntos con el primario. No es una entidad: no ensucia la lista de reproductores.
if (!Array.isArray(playCtx.group)) playCtx.group = []
function saveCtx() {
  try { localStorage.setItem('vass-playctx', JSON.stringify(playCtx)) } catch { /* lleno */ }
}

export function setGroup(ids) {
  playCtx.group = [...new Set(ids)]
  saveCtx()
}

// a quién mandamos junto con este reproductor: si el mando sale del primario
// o de cualquier efímero, viajan todos (el servidor filtra quién soporta)
function withMembers(playerId) {
  const g = playCtx.group || []
  if (playerId === playCtx.playerId || g.includes(playerId))
    return [playCtx.playerId, ...g].filter((x) => x != null && x !== playerId)
  return []
}

// miembros efectivos del reproductor controlado: si es un grupo entidad,
// los suyos; si no, él más los efímeros marcados en la barra
export function groupInfo() {
  const p = players.value.find((x) => x.id === playCtx.playerId) || null
  if (p?.kind === 'group') return { primary: p, ids: [...(p.members || [])] }
  const ids = [playCtx.playerId, ...(playCtx.group || [])].filter((x) => x != null)
  return { primary: p, ids: [...new Set(ids)] }
}

// estado combinado de varios reproductores (lo que pinta la barra cuando hay
// grupo): jugando si alguno juega, en pausa si no juega ninguno y alguno está
// en pausa; metadatos del miembro activo
export function aggNow(ids) {
  const es = nowPlaying.value.filter((n) => ids.includes(n.id))
  if (!es.length) return null
  if (es.length === 1) return es[0]
  const playing = es.some((e) => e.playing)
  const paused = !playing && es.some((e) => e.paused)
  const first = es.find((e) => e.playing || e.paused) || es[0]
  const vols = es.map((e) => e.volume).filter((v) => v != null)
  return { ...first,
    state: playing ? 'playing' : paused ? 'paused' : '',
    playing, paused,
    supports_pause: es.some((e) => e.supports_pause),
    supports_seek: es.some((e) => e.supports_seek),
    supports_volume: es.some((e) => e.supports_volume),
    volume: vols.length ? vols.reduce((a, b) => a + b, 0) / vols.length : null,
    members: es.map((e) => e.name) }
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

// ¿está este reproductor activo (sonando o en pausa)? El Web se mira en el
// propio <video>; los externos, en el sondeo de now_playing.
export function isActiveOn(p) {
  return p.kind === 'browser'
    ? webPlayer.active
    : !!nowPlaying.value.find((x) => x.id === p.id && (x.playing || x.paused))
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
  startWatchHb()
}

// --- corazón de visionado del reproductor Web -------------------------------
// La posición del <video> es la única exacta que tenemos: la mandamos cada 15 s
// mientras juega y también al pausar/parar (el "ended" llega como pausa con el
// contador al final, y el servidor lo convierte en "visto").
function reportWebPos() {
  if (!playCtx.itemKey) return
  const p = players.value.find((x) => x.id === playCtx.playerId)
  if (p?.kind !== 'browser') return
  // ojo: al parar, active ya es false — el contador del <video> sigue en su
  // último sitio y es justo el último latido que queremos mandar
  reportWatch({ itemKey: playCtx.itemKey, kind: playCtx.watchKind || 'movie',
                title: playCtx.title, position: webPlayer.currentTime,
                duration: webPlayer.duration })
}
let hbTimer = null
function startWatchHb() {
  if (hbTimer) return
  hbTimer = setInterval(() => { if (webPlayer.playing) reportWebPos() }, 15000)
  watch(() => webPlayer.playing, (now, prev) => { if (prev && !now) reportWebPos() })
  watch(() => webPlayer.active, (now, prev) => { if (prev && !now) reportWebPos() })
}

// el reproductor por defecto es el de la propia pestaña (como MA)
export function defaultPlayer() {
  return players.value.find((p) => p.kind === 'browser') || players.value[0] || null
}

export async function playOn(playerId, target, audio = '', subs = '', meta = {}, start = 0) {
  // el envío puede tardar (remux, horno, subs quemados): la barra global lo
  // enseña aunque el usuario cambie de sección mientras
  const pname = players.value.find((p) => p.id === playerId)?.name || `#${playerId}`
  startTask('send', i18n.global.t('play.sendingTo', { player: pname }))
  try {
    return await playOnInner(playerId, target, audio, subs, meta, start)
  } finally {
    endTask('send')
  }
}

async function playOnInner(playerId, target, audio, subs, meta, start) {
  const r = await api.post('/api/play',
    { player_id: playerId, target, audio, subs, caps: browserCaps(),
      members: withMembers(playerId), start: Math.round(start || 0),
      watch_kind: meta.watchKind || '' })
  if (playerId !== playCtx.playerId) playCtx.group = []   // cambiar de destino desagrupa
  if (r.browser) {
    playWeb(r.url, r.title, r.via, r.duration, r.cacheKey || '', r.start || 0)
    setSubTrack(meta.subsVtt || '')   // VS de VOD Dispatcharr: track VTT lateral
  }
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
  playCtx.itemKey = r.item_key || ''
  playCtx.watchKind = meta.watchKind || ''
  // ficha TMDB de ficheros sueltos: la barra ampliada la pinta igual que la
  // de Plex (que esta vez viene de la API, no del servidor de medios)
  playCtx.meta = meta.ficha || null
  saveCtx()
  if (r.subsPending) {
    // los subs pedidos se están extrayendo: esta vez irán sin ellos
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: i18n.global.t('play.subsPending'),
    }))
  }
  // en grupos, si algún miembro no respondió el resto sí lo hicieron: avisar
  if (r.errors?.length) {
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: i18n.global.t('play.groupPartial', { errors: r.errors.join('; ') }),
    }))
  }
  return r
}

// reproducir un item de plugin ({ref, title, poster…}): el target kind='plugin'
// lo resuelve el backend (registry.resolve) y lo sirve por su relay. Lo usan
// la búsqueda y las fuentes de plugins en Browse — mismo gesto que lo nativo.
// opts.audio / opts.subs: pista elegida en la ficha (índice del master o
// idioma); viajan como aindex/sindex viajan para los aparatos.
export async function playPluginItem(provider, item, opts = {}) {
  const p = opts.player || players.value.find((x) => x.id === playCtx.playerId)
                || defaultPlayer()
  if (!p) throw new Error(i18n.global.t('players.none'))
  const target = { kind: 'plugin', provider, ref: item.ref,
                   title: item.title, duration: item.duration
                   || Math.round((item.duration_ms || 0) / 1000) }
  const meta = { title: item.title,
                 subtitle: item.program || item.channel || '',
                 thumb: item.poster || '' }
  const r = await playOn(p.id, target, opts.audio || '', opts.subs || '', meta)
  window.dispatchEvent(new CustomEvent('vass:toast', {
    detail: i18n.global.t('play.started', { title: r.title, player: r.player }),
  }))
  return r
}

// reproducir el último target en otro reproductor (la hoja «Reproductores»):
// se lleva también el punto por donde íbamos — cambiar de sofá no es empezar de nuevo
export async function switchTo(playerId) {
  if (!playCtx.target) return Promise.reject(new Error('nada que reproducir'))
  let start = resumeAt(playCtx.itemKey)
  if (webPlayer.active && webPlayer.playing) start = Math.round(webPlayer.currentTime)
  return playOn(playerId, playCtx.target, playCtx.audio, playCtx.subs,
    { title: playCtx.title, subtitle: playCtx.subtitle, thumb: playCtx.thumb,
      art: playCtx.art, ficha: playCtx.meta, watchKind: playCtx.watchKind }, start)
}

// cambiar el destino por defecto sin reproducir nada (agrupar desde la barra)
export function setActivePlayer(id) {
  playCtx.playerId = id
  saveCtx()
}

export async function stopOn(playerId) {
  const p = players.value.find((x) => x.id === playerId)
  if (p?.kind === 'browser') stopWeb()
  markControlled(playerId, 'idle')
  try {
    return await api.post('/api/play/stop',
      { player_id: playerId, members: withMembers(playerId) })
  } finally { refreshNow() }
}

// La acción de HA es casi instantánea, pero el icono salía del polling de
// now_playing (5 s): parece que va lenta. Cambiamos el estado local al pulsar
// (optimista) y el sondeo de fondo solo corrige la verdad.
function markOne(playerId, state) {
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
// el mando llega al primario y a todos los controlados (grupo entidad o efímero)
function markControlled(playerId, state) {
  const ids = new Set([playerId, ...withMembers(playerId)])
  if (playerId === playCtx.playerId) for (const i of groupInfo().ids) ids.add(i)
  for (const id of ids) markOne(id, state)
}

export async function pauseOn(playerId) {
  markControlled(playerId, 'paused')
  try {
    return await api.post('/api/play/pause',
      { player_id: playerId, members: withMembers(playerId) })
  } finally { refreshNow() }
}

export async function resumeOn(playerId) {
  markControlled(playerId, 'playing')
  try {
    return await api.post('/api/play/resume',
      { player_id: playerId, members: withMembers(playerId) })
  } finally { refreshNow() }
}

// Seek en reproductores tontos (el Show): el servidor para y relanza con
// offset. Optimista: la barra salta al destino mientras el proxy arranca;
// la posición estimada de cada miembro viaja con ella o el sondeo la
// devolvería al punto viejo.
export async function seekOn(playerId, position) {
  const ids = new Set([playerId, ...withMembers(playerId)])
  if (playerId === playCtx.playerId) for (const i of groupInfo().ids) ids.add(i)
  for (const id of ids) {
    const n = nowPlaying.value.find((x) => x.id === id)
    if (n && n.position != null) {
      n.position = Math.round(position)
      n._posTs = Date.now()
      // el aparato pasará por loading unos segundos: pintamos buffering ya
      // para que la barra no colapse antes del primer sondeo
      n.state = 'buffering'
      n.playing = true
      n.paused = false
    }
  }
  try {
    return await api.post('/api/play/seek',
      { player_id: playerId, position: Math.round(position),
        members: withMembers(playerId) })
  } finally { refreshNow() }
}

// volumen: con grupo manda el nivel a primario y miembros; solo=true es el
// slider individual de la hoja de volumen (no arrastra a los demás)
export async function setVolOn(playerId, level, solo = false) {
  return api.post('/api/play/volume',
    { player_id: playerId, level, members: solo ? [] : withMembers(playerId) })
}
