import { reactive } from 'vue'
import { api } from './api'

// Estado de posesión de una tanda de series, calculado en el servidor en
// UN solo viaje (/api/libstate): cruza las temporadas locales (campo
// `seasons` de /api/inlibrary) con la ficha TMDB (total y estado).
// states[tmdb_id] = { state, complete, total, have } con:
//   state 'complete'→ las tienes todas, siga viva o haya terminado (verde)
//   state 'ended'   → cancelada Y con temporadas fuera: quizá no salgan
//                     nunca las que faltan (borde rojo)
//   state 'partial' → en emisión pero faltan temporadas (borde lila)
//   sin estado      → sin datos: se queda el badge verde de siempre
// Ojo: `states` es reactive (no ref) a propósito — lo devolvemos dentro de
// un objeto plano y Vue sólo desenvuelve refs en el nivel raíz del setup;
// con ref, `libState.states[id]` sería siempre undefined.
export function useSeriesState() {
  const states = reactive({})
  const seen = new Set()
  async function check(pairs) {   // [[tmdb_id, temporadas_locales], ...]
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
    } catch { /* sin datos TMDB: verde de siempre */ }
  }
  return { states, check }
}
