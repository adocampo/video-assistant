// Pure helpers for plugin configuration and source listings — no Vue, no api,
// so the node tests can exercise them directly.

// The generic config form the manifest declares (config_schema): one field per
// schema key, filled from the plugin's current config ('' when unset). Both
// the sources hub (inline form) and the plugin's settings page ride this.
export function configFields(schema, current = {}) {
  const cur = current || {}
  return Object.fromEntries((schema || []).map((f) => [f.key, cur[f.key] ?? '']))
}

// Plugins that may be offered as sources: everything except those that
// declared `capabilities.browse: false` (the core resolves the declaration
// into `navigable`; the rule is by declaration, never by name).
export function navigablePlugins(list) {
  return (list || []).filter((p) => p.navigable !== false)
}
