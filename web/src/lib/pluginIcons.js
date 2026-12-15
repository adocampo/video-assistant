// A plugin's brand belongs to the plugin: its manifest declares `icon` and
// the server serves that file from inside the package at
// GET /api/plugins/{id}/icon. The core ships no plugin brands — it only
// knows how to look one up. Views carry different handles for a plugin
// source (the plugin id, one of its provider ids, or just the display name
// a badge received as source_name), so the index answers all three; a source
// that resolves to nothing rides the neutral glyph, never a hardcoded brand.
// Pure module (no api, no DOM): the loader lives in lib/plugins.js.

const norm = (s) => String(s || '').trim().toLowerCase()

/** Index a /api/plugins answer into {byId, byProvider, byName} → icon URL.
 *  A plugin without an icon is simply absent: lookup answers '' (no URL). */
export function indexPluginIcons(list) {
  const idx = { byId: {}, byProvider: {}, byName: {} }
  for (const p of list || []) {
    const icon = (p.icon || '').trim()
    if (!icon) continue
    if (p.id) idx.byId[norm(p.id)] = icon
    for (const prov of p.providers || [])
      if (prov) idx.byProvider[norm(prov)] = icon
    if (p.name) idx.byName[norm(p.name)] = icon
  }
  return idx
}

/** The icon URL for whatever handle the view happens to have: exact plugin
 *  id first, then provider id, then display name. '' when nothing matches. */
export function lookupIcon(idx, id = '', name = '') {
  const key = norm(id)
  return idx.byId[key] || idx.byProvider[key] || idx.byName[norm(name)] || ''
}

/** A freshness store over the /api/plugins answer. The index is only as
 *  fresh as the answer it was built from, and a plugin installed while the
 *  page is open must not stay a puzzle until the next reload: `ensure`
 *  refetches when the answer ages past `ttl`, and a view that already lists
 *  plugins (the sources hub, the plugins page) `prime`s the store with its
 *  own fresh answer — a row and its icon can then never disagree. A failed
 *  fetch keeps the old index and the next `ensure` retries. Pure: the
 *  fetcher and the clock are injected, so the node tests drive it all. */
export function createIconStore({ fetchList, now = () => Date.now(),
                                  ttl = 60_000 }) {
  let idx = indexPluginIcons([])
  let at = -Infinity       // when the current index was built (-∞ = never)
  let inflight = null
  const subs = new Set()
  const set = (list) => {
    idx = indexPluginIcons(list)
    at = now()
    for (const fn of subs) fn(idx)
  }
  return {
    index: () => idx,
    onChange: (fn) => { subs.add(fn); return () => subs.delete(fn) },
    prime: (list) => { if (Array.isArray(list)) set(list) },
    ensure() {
      if (inflight || now() - at < ttl) return inflight
      inflight = Promise.resolve()
        .then(fetchList)
        .then((list) => { if (Array.isArray(list)) set(list) })
        .catch(() => {})     // keep the old index: the next call retries
        .finally(() => { inflight = null })
      return inflight
    },
  }
}
