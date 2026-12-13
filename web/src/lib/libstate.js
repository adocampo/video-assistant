import { reactive } from 'vue'
import { api } from './api'

// Ownership state of a batch of series, computed on the server in a single
// trip (/api/libstate): it crosses local seasons (the `seasons` field of
// /api/inlibrary) with the TMDB detail (total and status).
// states[tmdb_id] = { state, complete, total, have } with:
//   state 'airing'   → currently airing
//   state 'ended'    → finished (its story ended)
//   state 'canceled' → canceled
// And `complete` says whether you have all the seasons. The five colors of
// the frame (blue=current, purple=missing, green=finished and complete,
// orange=canceled and complete, red=canceled and missing) are woven into
// each view with the state+complete pair.
//   no state      → no data: the usual green badge stays
// Note: `states` is reactive (not a ref) on purpose — we return it inside a
// plain object and Vue only unwraps refs at the root level of setup; with a
// ref, `libState.states[id]` would always be undefined.
export function useSeriesState() {
  const states = reactive({})
  const seen = new Set()
  async function check(pairs) {   // [[tmdb_id, local_seasons], ...]
    const todo = []
    for (const [id, have] of pairs) {
      const k = String(id || '')
      if (!k || !have || seen.has(k)) continue
      seen.add(k)
      todo.push(`${k}:${have}`)
    }
    if (!todo.length) return
    try {
      const r = await api.get('/api/libstate', { tv: todo.join(',') })
      Object.assign(states, r || {})
    } catch { /* no TMDB data: the usual green */ }
  }
  return { states, check }
}
