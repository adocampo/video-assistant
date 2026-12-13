// id → provider map (plex | jellyfin | local | nfs | cifs…) for the badges
// on detail pages, which don't always carry the library along. A couple of
// requests for the whole SPA: grids and detail pages share the maps.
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
