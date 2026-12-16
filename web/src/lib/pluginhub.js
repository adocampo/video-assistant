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

// the paging answer of a section mirrors browse's: `more` already decided
// server-side; the view only asks for the next page when it says so
export function nextOffset(answer) {
  return (answer?.offset || 0) + (answer?.items?.length || 0)
}
