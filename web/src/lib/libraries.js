import { ref } from 'vue'
import { api } from './api'

// Cache of registered libraries, shared by the whole SPA: the toolbar needs
// to know the category (series/movies) of the route's libId from the first
// frame, without waiting for the detail to load (no "Movies" while a series
// episode is arriving). loadLibraries() is idempotent: concurrent calls share
// the trip and a fresh refresh doesn't repeat.
export const libraries = ref([])
let inflight = null
let lastLoad = 0

export function loadLibraries(force = false) {
  if (inflight) return inflight
  if (!force && libraries.value.length && Date.now() - lastLoad < 30000)
    return Promise.resolve(libraries.value)
  inflight = api.get('/api/libraries')
    .then((r) => {
      libraries.value = r || []
      lastLoad = Date.now()
      return libraries.value
    })
    .finally(() => { inflight = null })
  return inflight
}

// Route libId (string) → library or null; null if we don't know it yet
export function libraryOf(libId) {
  if (libId === undefined || libId === null || libId === '') return null
  const id = Number(libId)
  return libraries.value.find((l) => l.id === id) || null
}
