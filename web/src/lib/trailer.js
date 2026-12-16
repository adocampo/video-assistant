// Who can play a `yt:` ref: the TMDB card offers its Trailer only when some
// installed, enabled provider DECLARES it resolves that prefix (ref_prefixes,
// docs/plugins.md) — the rule is by declaration, never by a plugin name.

export function ytRefProvider(plugins) {
  for (const p of plugins || []) {
    if (!p || p.state === 'disabled' || p.state === 'failed') continue
    for (const pr of p.providers_detail || []) {
      if (!pr || pr.enabled === false) continue
      if ((pr.ref_prefixes || []).includes('yt:'))
        return { provider: pr.id, pluginId: p.id }
    }
  }
  return null
}
