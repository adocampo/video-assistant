// The command palette's navigation model, as pure functions so the keyboard
// can be tested without a DOM (node:test drives exactly what the component
// paints): one flat list of rows — chips, then recents and pages (no query)
// or live results and «view all» (query typed) — that the arrows walk.
//
// The filter chips classify what CAN be classified and stay honest about
// the rest: plugin items only say «live» or nothing, so Películas/Series
// never guess them in — they live under Todo and Plugins.

export const FILTERS = ['all', 'movie', 'show', 'tv', 'plugin']

// the «Páginas» shortcuts: lucide icon names + i18n label keys
export const PAGES = [
  { to: '/', icon: 'compass', label: 'nav.discover' },
  { to: '/browse', icon: 'folder', label: 'palette.pageBrowse' },
  { to: '/movies', icon: 'clapperboard', label: 'nav.movies' },
  { to: '/series', icon: 'tv-minimal', label: 'nav.shows' },
  { to: '/tv', icon: 'tv', label: 'palette.pageTv' },
  { to: '/library/libraries', icon: 'database', label: 'nav.libraries' },
  { to: '/plugins', icon: 'puzzle', label: 'nav.pluginsList' },
  { to: '/settings', icon: 'settings', label: 'nav.settings' },
]

// /api/search items split by what they are: library rows vs guide airings
export function splitLocal(items) {
  const library = [], tv = []
  for (const it of items || []) (it.kind === 'airing' ? tv : library).push(it)
  return { library, tv }
}

// which chips a row belongs to (see the header note for the honesty rule).
// A live plugin item rides TWO chips: it's a broadcast (TV) and it comes
// from a plugin (Plugins) — the chips are views over the same hits, not a
// partition. Películas/Series never guess plugin items in.
export function rowClass(group, item) {
  if (group === 'library') return [item.kind === 'movie' ? 'movie' : 'show']
  if (group === 'tv') return ['tv']
  if (group === 'tmdb') return [item.kind === 'tv' ? 'show' : 'movie']
  if (group === 'plugin') return item.live ? ['tv', 'plugin'] : ['plugin']
  return ['other']
}

export function passes(filter, classes) {
  return filter === 'all' || classes.includes(filter)
}

// The flat row list in arrow order: chips first (they're part of the walk),
// then with no query the recents and the pages, with a query the live
// results grouped (Biblioteca / TV / Plugins / No lo tienes) and the
// «view all» row that commits the query to the classic results page.
export function buildRows({ filter = 'all', query = '', recent = [],
                            library = [], tv = [], plugins = [], tmdb = [] }) {
  const rows = FILTERS.map((f) => ({ type: 'chip', filter: f }))
  if (!(query || '').trim()) {
    for (const text of recent) rows.push({ type: 'recent', text })
    for (const p of PAGES) rows.push({ type: 'page', ...p })
    return rows
  }
  const keep = (group, item) => passes(filter, rowClass(group, item))
  for (const it of library)
    if (keep('library', it)) rows.push({ type: 'result', group: 'library', item: it })
  for (const it of tv)
    if (keep('tv', it)) rows.push({ type: 'result', group: 'tv', item: it })
  for (const g of plugins) {
    const items = (g.items || []).filter((it) => keep('plugin', it))
    for (const it of items)
      rows.push({ type: 'result', group: 'plugin', item: it, meta: g })
  }
  for (const it of tmdb)
    if (keep('tmdb', it)) rows.push({ type: 'result', group: 'tmdb', item: it })
  rows.push({ type: 'all' })
  return rows
}

// arrows walk the list and wrap (Music Assistant wraps too; with the chips
// at the top, wrapping is how you get back to them without holding Up)
export function moveSel(len, idx, delta) {
  if (!len) return -1
  if (idx < 0) return delta > 0 ? 0 : len - 1
  return (idx + delta + len) % len
}

// «Búsquedas recientes»: newest first, no repeats (case-insensitive),
// capped — the palette shows half a dozen, not a diary
export function pushHistory(list, q, max = 6) {
  q = String(q || '').trim()
  const out = []
  const seen = new Set()
  for (const x of (q ? [q] : []).concat(list || [])) {
    const s = String(x || '').trim()
    const k = s.toLowerCase()
    if (s && !seen.has(k)) { seen.add(k); out.push(s) }
  }
  return out.slice(0, max)
}

export function removeHistory(list, q) {
  return (list || []).filter((x) => x !== q)
}
