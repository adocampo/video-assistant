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

// The hero player's embed (owner, 20-dic: the trailer plays INSIDE the ficha,
// as the hero, not on another screen): the YouTube key TMDB publishes, served
// nocookie, autoplaying from the click that asked for it, fullscreen-capable.
// Pure so the tests can pin the shape.
export function ytEmbed(key) {
  if (!key) return ''
  return 'https://www.youtube-nocookie.com/embed/'
    + encodeURIComponent(key)
    + '?autoplay=1&rel=0&modestbranding=1&playsinline=1'
}
