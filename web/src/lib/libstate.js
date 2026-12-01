import { reactive } from 'vue'
import { api } from './api'

// Estado de posesión de una tanda de series, calculado en el servidor en
// UN solo viaje (/api/libstate): cruza las temporadas locales (campo
// `seasons` de /api/inlibrary) con la ficha TMDB (total y estado).
// states[tmdb_id] = { state, complete, total, have } con:
//   state 'airing'   → en emisión
//   state 'ended'    → finalizada (terminó su historia)
//   state 'canceled' → cancelada
// Y `complete` dice si tienes todas las temporadas. Los cinco colores del
// marco (azul=al día, lila=faltan, verde=finalizada y entera, naranja=
// cancelada y entera, rojo=cancelada y faltan) se tejen en cada vista con
// la pareja state+complete.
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
