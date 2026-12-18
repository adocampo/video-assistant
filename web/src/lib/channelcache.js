// The state of a paged plugin list, kept in memory for the life of the page:
// the pages already accumulated and the scroll the user left behind. The
// owner's flow: enter a video from position 180 of the grid, come back with
// the browser's «back» — the grid paints at once with its pages and lands
// where it was, no reload from zero. Same shape as the search cache before
// it: memory, not storage, so an F5 honestly starts fresh. The cap keeps
// memory honest: the least-recently-used entry goes first. Two lists share
// the rules: a channel card (channelCache, keyed by ref) and a hub section
// (sectionCache, keyed by section id — «Ver más tarde» pages like a channel).

const MAX_ENTRIES = 8

export function cacheKey(pluginId, provider, ref) {
  return `${pluginId}|${provider}|${ref}`
}

export function createChannelCache({ max = MAX_ENTRIES } = {}) {
  // Map keeps insertion order: the first key is the least recently used
  const entries = new Map()

  function get(key) {
    const e = entries.get(key)
    if (!e) return null
    entries.delete(key); entries.set(key, e)   // touch: most recent use last
    return e
  }

  function put(key, data) {
    entries.delete(key)
    entries.set(key, { data })
    while (entries.size > max) entries.delete(entries.keys().next().value)
  }

  function drop(key) { entries.delete(key) }
  // one account mutation can stale every list it feeds (unsubscribing from
  // a channel touches every personal section that could show it): the whole
  // family goes, the next visit re-reads the truth
  function dropPrefix(prefix) {
    for (const k of [...entries.keys()])
      if (k.startsWith(prefix)) entries.delete(k)
  }

  return { get, put, drop, dropPrefix,
           size: () => entries.size,
           clear: () => entries.clear() }
}

// the one the views use
export const channelCache = createChannelCache()
// the one the hub sections use: same LRU, keyed by section instead of ref
export const sectionCache = createChannelCache()
