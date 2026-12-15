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
