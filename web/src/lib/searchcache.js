// The last answer per query, kept in memory for the life of the page. The
// owner's complaint: entering a ficha from /search and coming back with the
// browser's «back» repeated the whole search (native + TMDB + plugin fan-out)
// just to paint what was already on screen seconds ago. The view paints the
// cached answer at once and only pays the network when the entry is old —
// then the refresh rides in the background, silent, and the rows swap under
// the user without a loading bar.
//
// Memory, not sessionStorage: the flow to serve is SPA navigation (back), and
// a full reload deserves an honest fresh search. The cap keeps memory honest:
// the least-recently-used query goes first.

export const STALE_MS = 60_000   // same 60 s the Discover SWR uses
const MAX_ENTRIES = 24

// the key folds case and surrounding space: «Blade Runner » and «blade runner»
// are the same search; the language rides too (the answer is localized)
export function cacheKey(q, lang = '') {
  return `${lang}|${String(q || '').trim().toLowerCase()}`
}

export function createSearchCache({ now = () => Date.now(),
                                    staleMs = STALE_MS,
                                    max = MAX_ENTRIES } = {}) {
  // Map keeps insertion order: the first key is the oldest untouched entry
  const entries = new Map()

  function get(q, lang = '') {
    const key = cacheKey(q, lang)
    const e = entries.get(key)
    if (!e) return null
    entries.delete(key); entries.set(key, e)   // touch: most recent use last
    return e
  }

  function put(q, lang, data) {
    const key = cacheKey(q, lang)
    entries.delete(key)
    entries.set(key, { data, ts: now() })
    while (entries.size > max) entries.delete(entries.keys().next().value)
  }

  function isStale(entry) {
    return !entry || now() - entry.ts > staleMs
  }

  return { get, put, isStale,
           size: () => entries.size,
           clear: () => entries.clear() }
}

// the one the views use
export const searchCache = createSearchCache()
