// Mapa id → proveedor (plex | jellyfin | local | nfs | cifs…) para los badges
// de las fichas, que no siempre viajan con la librería a cuestas. Un par de
// peticiones para toda la SPA: rejillas y fichas comparten los mapas.
import { ref } from 'vue'
import { api } from './api'

const libs = ref({})
let libsPromise = null
export function libProviders() {
  if (!libsPromise) {
    libsPromise = api.get('/api/libraries')
      .then((rows) => {
        libs.value = Object.fromEntries(
          (rows || []).map((l) => [l.id, l.source_kind || 'other']))
      })
      .catch(() => { libsPromise = null })
  }
  return libs
}

const srcs = ref({})
let srcsPromise = null
export function srcProviders() {
  if (!srcsPromise) {
    srcsPromise = api.get('/api/sources')
      .then((rows) => {
        srcs.value = Object.fromEntries(
          (rows || []).map((s) => [s.id, s.kind || 'other']))
      })
      .catch(() => { srcsPromise = null })
  }
  return srcs
}
