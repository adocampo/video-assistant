// Watch state: what is watched, what is half-watched, and where to resume.
// A reactive map (item_key → state) loaded at startup; the Web player's
// heartbeat and the server's estimation job keep it up to date.
import { ref } from 'vue'
import { api } from './api'

export const watchMap = ref({})

export async function loadWatch() {
  try {
    const list = await api.get('/api/watch')
    watchMap.value = Object.fromEntries(list.map((w) => [w.item_key, w]))
  } catch { /* no session yet */ }
}

export function plexKey(libId, ratingKey) { return `plex:${libId}:${ratingKey}` }
export function fileKey(srcId, path) { return `file:${srcId}:${path}` }

export function watchOf(key) { return (key && watchMap.value[key]) || null }

export function isWatched(key) { return !!watchOf(key)?.completed }

// VASS state wins; if VASS knows nothing about the item, we fall back to
// Plex's viewCount (what Plex already saw counts without forcing a manual
// mark). Our "unmark" writes a zero row, so the opposite can win too:
// saying "unseen" about an episode Plex saw is valid.
export function seenFor(key, plexSeen = false) {
  const w = watchOf(key)
  return w ? !!w.completed : !!plexSeen
}

// Seconds to resume (0 = from scratch): neither timid starts nor nearly-finished
// If VASS knows nothing about the item, we use the offset Plex stores for
// items started outside VASS (viewOffset in ms).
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
                                    thumb = '',
                                    position = 0, duration = 0, completed = false }) {
  if (!itemKey) return
  const prev = watchMap.value[itemKey] || {}
  const next = { ...prev, item_key: itemKey, kind, title: title || prev.title || '',
                 thumb: thumb || prev.thumb || '',
                 position: Math.round(position), duration: Math.round(duration) || prev.duration || 0,
                 completed: completed || prev.completed || false }
  if (completed) next.position = next.duration || next.position
  watchMap.value[itemKey] = next
  try {
    await api.post('/api/watch', { item_key: itemKey, kind, title, thumb,
      position: Math.round(position), duration: Math.round(duration), completed })
  } catch { /* the server has its own estimation */ }
}

export async function markSeen({ itemKey, kind = 'movie', title = '', duration = 0 }) {
  await api.post('/api/watch/seen', { item_key: itemKey, kind, title, duration })
  await loadWatch()
}

export async function markUnseen(itemKey) {
  await api.delete(`/api/watch?item_key=${encodeURIComponent(itemKey)}`)
  // the server stores an explicit "unseen" (see mark_unwatched): mirror locally
  const prev = watchMap.value[itemKey] || {}
  watchMap.value = { ...watchMap.value,
                     [itemKey]: { ...prev, item_key: itemKey, position: 0,
                                  completed: false } }
}

// Mark seen/unseen in bulk: the grid selection, a whole season or a series.
// The server expands series/seasons into their episodes.
export async function bulkWatch(libId, keys, watched) {
  if (!keys.length) return
  await api.post('/api/watch/bulk', { lib_id: Number(libId), keys, watched })
  await loadWatch()   // badges up to date
}

// Tracks chosen per item (audio language / subtitle id / resolution): saved
// on playback and the detail page preloads them next time. The server stores
// them in its key-value table, so they travel with the user session.
export const playPrefs = ref({})
let prefsReady_ = false
export function prefsReady() { return prefsReady_ }

export async function loadPrefs() {
  try {
    const d = await api.get('/api/watch/prefs')
    playPrefs.value = d && typeof d === 'object' ? d : {}
    prefsReady_ = true
  } catch { /* no session yet */ }
}

export function savePrefs(itemKey, audio, sub, q) {
  playPrefs.value = { ...playPrefs.value,
                      [itemKey]: { audio: audio || '', sub: sub || '', q: q || '' } }
  api.put('/api/watch/prefs', { item_key: itemKey, audio: audio || '',
                                sub: sub || '', q: q || '' })
    .catch(() => {})
}

export function fmtResume(sec) {
  sec = Math.round(sec || 0)
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60
  const p = (n) => String(n).padStart(2, '0')
  return h ? `${h}:${p(m)}:${p(s)}` : `${m}:${p(s)}`
}
