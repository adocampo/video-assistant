// The Plugins tab as a hub: which installed plugins get a card, and where the
// card leads. Pure so the node tests can pin the rules — the tab is built by
// declaration alone: a provider shows a card only when the core says it has
// hub sections (sections() AND section(), see docs/plugins.md), a dead or
// turned-off plugin contributes nothing, and a provider the user switched
// off stays out too. No plugin name is ever known here.

// cards for the hub: one per provider that declares sections, tagged with
// its plugin (the view that opens rides /plugins/{pluginId}/{provider})
export function hubCards(list) {
  const out = []
  for (const p of list || []) {
    if (p.state === 'disabled' || p.state === 'failed') continue
    // A plugin declaring `capabilities.nav: "browse"` (Netflix, Movistar…)
    // is a full catalogue: its home is the Browse grid, with its apartados
    // and their counts — the Plugins group is left for plugins that are a
    // destination in themselves (YouTube for now). The declaration hides the
    // sidebar entry, it never retires the view: an old /plugins/… link or a
    // hand-typed URL still opens.
    if ((p.capabilities || {}).nav === 'browse') continue
    for (const pr of p.providers_detail || []) {
      if (!pr || !pr.sections || pr.enabled === false) continue
      out.push({
        pluginId: p.id,
        provider: pr.id,
        title: pr.title || p.name || pr.id,
        plugin: p.name || p.id,
        icon: p.icon || '',
      })
    }
  }
  return out
}

// flat sidebar entries for the Plugins group: one per provider that declares
// sections, each opening its section view directly (/plugins/{pluginId}/
// {provider}) with the plugin's own art. The group IS these entries — the
// hub row is gone (a «Plugins» group holding a «Plugins» row said plugins
// twice) and Transcodificación/Home Assistant live in Ajustes now. `icon` is
// the fallback glyph for when the plugin art doesn't load.
export function pluginNavItems(list) {
  return hubCards(list).map((c) => ({
    to: `/plugins/${encodeURIComponent(c.pluginId)}/${encodeURIComponent(c.provider)}`,
    label: c.title,
    img: c.icon,
    icon: 'puzzle',
  }))
}

// the old /plugins card view died (the sidebar entry IS the parent: the
// tabbed view is the root): the route only survives as the door for old
// links, and it lands on the first declared plugin's tabs — nothing
// declares, nothing to land on (the caller falls home).
export function firstHubPath(list) {
  const c = hubCards(list)[0]
  return c
    ? `/plugins/${encodeURIComponent(c.pluginId)}/${encodeURIComponent(c.provider)}`
    : ''
}

// the paging answer of a section mirrors browse's: `more` already decided
// server-side; the view only asks for the next page when it says so
export function nextOffset(answer) {
  return (answer?.offset || 0) + (answer?.items?.length || 0)
}

// The tabbed section view lands on the provider's main section: the one that
// declares `main: true` (first declaration wins), or the first in the list
// when nobody declares — the order of tabs is the order of the list, the
// core and the SPA never reorder (contract: docs/plugins.md).
export function mainSection(sections) {
  const list = (sections || []).filter((s) => s && s.id)
  const main = list.find((s) => s.main)
  return (main || list[0] || {}).id || ''
}
