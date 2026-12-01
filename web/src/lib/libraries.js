import { ref } from 'vue'
import { api } from './api'

// Caché de librerías dada de alta, compartida por toda la SPA: el toolbar
// necesita saber la categoría (series/pelis) del libId de la ruta desde el
// primer fotograma, sin esperar a que la ficha cargue (nada de «Películas»
// mientras llega un episodio de una serie). loadLibraries() es idempotente:
// las llamadas concurrentes comparten viaje y un refresco fresco no repite.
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

// libId de ruta (string) → librería o null; null si aún no la conocemos
export function libraryOf(libId) {
  if (libId === undefined || libId === null || libId === '') return null
  const id = Number(libId)
  return libraries.value.find((l) => l.id === id) || null
}
