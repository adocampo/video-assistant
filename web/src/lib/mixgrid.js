// The house's paging rules for plugin grids (owner, 19-dic): the plugin only
// declares offset — the pagination UX is the CORE's job. Every plugin grid
// chains pages automatically (IntersectionObserver on a sentinel) and the
// «load more» button survives only as a fallback: a browser without the
// observer, or a page that blew up and needs a deliberate retry. These rules
// are pure so the node tests can pin them: interleave, zero-duplicate merges,
// honest pacing (an empty page ends a source even while `more` promises) and
// the per-provider timeout that keeps a slow plugin from freezing the grid.

// round-robin weave of sources: [a1,a2,…],[b1,b2,…] → a1,b1,a2,b2,…, leftovers
// last. Each source keeps its own order (the core never reorders a plugin).
export function interleave(sources) {
  const list = (sources || []).filter((s) => s && s.length)
  const out = []
  for (let i = 0; ; i++) {
    let any = false
    for (const s of list) {
      if (i < s.length) { out.push(s[i]); any = true }
    }
    if (!any) return out
  }
}

// append a page with zero duplicates: only items whose key isn't on the grid
// yet survive (providers whose window shifts between pages repeat rows), and
// a page that repeats a row inside itself enters once
export function freshItems(items, incoming, keyOf) {
  const have = new Set((items || []).map(keyOf))
  const out = []
  for (const it of incoming || []) {
    const k = keyOf(it)
    if (have.has(k)) continue
    have.add(k)
    out.push(it)
  }
  return out
}

// honest pacing: `more` only keeps promising while pages actually arrive —
// a lying promise must not mean hammering the plugin with empty pages
export function pageMore(answer, gotCount) {
  return !!(answer && answer.more) && gotCount > 0
}

// the «load more» button is a fallback, never the way: infinite scroll rules
// whenever the observer exists and no page has failed
export function showFallbackButton({ more, failed, ioOk }) {
  return !!more && (!ioOk || !!failed)
}

// the view's search box sweeps the plugins under the same conditions as the
// default grid (owner, 19-dic): no provider filter of any kind active. A
// native library or a genre is Plex's business (a plugin can't honour
// someone else's filters), favorites are a local view, and a plugin provider
// already answers the box on its own
export function searchMixesPlugins({ activePlugin, activeLib, genres, favOnly }) {
  return !activePlugin && !activeLib && !favOnly && !(genres || []).length
}

// a slow provider can't freeze the grid: the call loses at `ms` and the
// source drops out of this round (the native grid answers on its own)
export function withTimeout(promise, ms, label = 'provider timeout') {
  let timer = null
  const guard = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(label)), ms)
  })
  return Promise.race([promise, guard]).finally(() => clearTimeout(timer))
}
