// The filter state of the Movies/Series views lives in the route query so
// F5 and pasted links paint the same grid (owner, 19-dic). Pure, so the
// node tests can pin the round trip: the multi-select source sets
// (`libs`, `plugins`), the genre list and favorites — plus the old
// single-source links (`lib`, `plugin`), which still ride.

const split = (v) => String(v ?? '').split(',').map((s) => s.trim()).filter(Boolean)

/** route.query → { libs:Set<number>, plugins:Set<string>, genres:[], fav } */
export function parseFilterQuery(query) {
  const q = query || {}
  let libs = split(q.libs).map(Number).filter((n) => Number.isFinite(n) && n > 0)
  let plugins = split(q.plugins)
  // the old single-source links still paint what they always painted
  if (!libs.length && q.lib) libs = split(q.lib).map(Number).filter((n) => Number.isFinite(n) && n > 0)
  if (!plugins.length && q.plugin) plugins = split(q.plugin)
  return {
    libs: new Set(libs),
    plugins: new Set(plugins),
    genres: split(q.genre),
    fav: q.fav === '1',
  }
}

/** the state → a route query; empty filters simply aren't written */
export function buildFilterQuery({ libs, plugins, genres, fav }) {
  const out = {}
  if (libs && libs.size) out.libs = [...libs].join(',')
  if (plugins && plugins.size) out.plugins = [...plugins].join(',')
  if (genres && genres.length) out.genre = genres.join(',')
  if (fav) out.fav = '1'
  return out
}
