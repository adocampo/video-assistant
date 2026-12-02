// Estado de visionado: qué visto, qué a medias, y dónde reanudar.
// Un mapa reactivo (item_key → estado) cargado al arrancar; los corazones del
// reproductor Web y el job de estimación del servidor lo mantienen al día.
import { ref } from 'vue'
import { api } from './api'

export const watchMap = ref({})

export async function loadWatch() {
  try {
    const list = await api.get('/api/watch')
    watchMap.value = Object.fromEntries(list.map((w) => [w.item_key, w]))
  } catch { /* sin sesión aún */ }
}

export function plexKey(libId, ratingKey) { return `plex:${libId}:${ratingKey}` }
export function fileKey(srcId, path) { return `file:${srcId}:${path}` }

export function watchOf(key) { return (key && watchMap.value[key]) || null }

export function isWatched(key) { return !!watchOf(key)?.completed }

// El estado de VASS manda; si VASS no sabe nada del ítem, caemos al viewCount de
// Plex (lo ya visto por Plex cuenta sin obligar a marcarlo a mano). Un
// «desmarcar» nuestro escribe fila a cero, así que también puede ganar la
// contraria: decir «no vista» sobre un capítulo visto por Plex vale.
export function seenFor(key, plexSeen = false) {
  const w = watchOf(key)
  return w ? !!w.completed : !!plexSeen
}

// segundos a reanudar (0 = desde cero): ni los arranques tímidos ni lo casi-terminado
// Si VASS no sabe nada del ítem, usamos el offset que Plex guarda para los que
// se empezaron fuera de VASS (viewOffset en ms).
export function resumeAt(key, plexMs = 0) {
  const w = watchOf(key)
  if (!w) {
    const s = Math.round((plexMs || 0) / 1000)
    return s >= 30 ? s : 0
  }
  if (w.completed || !w.position || w.position < 30) return 0
  if (w.duration && w.position > w.duration - 120) return 0
  return w.position
}

export function progressPct(key) {
  const w = watchOf(key)
  if (!w || w.completed || !w.duration) return 0
  return Math.min(100, Math.round((w.position / w.duration) * 100))
}

export async function reportWatch({ itemKey, kind = 'movie', title = '',
                                    position = 0, duration = 0, completed = false }) {
  if (!itemKey) return
  const prev = watchMap.value[itemKey] || {}
  const next = { ...prev, item_key: itemKey, kind, title: title || prev.title || '',
                 position: Math.round(position), duration: Math.round(duration) || prev.duration || 0,
                 completed: completed || prev.completed || false }
  if (completed) next.position = next.duration || next.position
  watchMap.value[itemKey] = next
  try {
    await api.post('/api/watch', { item_key: itemKey, kind, title,
      position: Math.round(position), duration: Math.round(duration), completed })
  } catch { /* el servidor ya tiene su propia estimación */ }
}

export async function markSeen({ itemKey, kind = 'movie', title = '', duration = 0 }) {
  await api.post('/api/watch/seen', { item_key: itemKey, kind, title, duration })
  await loadWatch()
}

export async function markUnseen(itemKey) {
  await api.delete(`/api/watch?item_key=${encodeURIComponent(itemKey)}`)
  // el servidor guarda un «no vista» expreso (véase mark_unwatched): local igual
  const prev = watchMap.value[itemKey] || {}
  watchMap.value = { ...watchMap.value,
                     [itemKey]: { ...prev, item_key: itemKey, position: 0,
                                  completed: false } }
}

// Marcar visto/no visto en lote: la selección de la rejilla, una temporada
// entera o una serie. El servidor expande series/temporadas a sus episodios.
export async function bulkWatch(libId, keys, watched) {
  if (!keys.length) return
  await api.post('/api/watch/bulk', { lib_id: Number(libId), keys, watched })
  await loadWatch()   // badges al día
}

// Pistas elegidas por ítem (idioma de audio / id de subtítulo): se guardan al
// reproducir y la ficha las precarga la próxima vez. El servidor las guarda en
// su tabla clave-valor, así que viajan con la sesión de usuario.
export const playPrefs = ref({})
let prefsReady_ = false
export function prefsReady() { return prefsReady_ }

export async function loadPrefs() {
  try {
    const d = await api.get('/api/watch/prefs')
    playPrefs.value = d && typeof d === 'object' ? d : {}
    prefsReady_ = true
  } catch { /* sin sesión aún */ }
}

export function savePrefs(itemKey, audio, sub) {
  playPrefs.value = { ...playPrefs.value, [itemKey]: { audio: audio || '', sub: sub || '' } }
  api.put('/api/watch/prefs', { item_key: itemKey, audio: audio || '', sub: sub || '' })
    .catch(() => {})
}

export function fmtResume(sec) {
  sec = Math.round(sec || 0)
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60
  const p = (n) => String(n).padStart(2, '0')
  return h ? `${h}:${p(m)}:${p(s)}` : `${m}:${p(s)}`
}
