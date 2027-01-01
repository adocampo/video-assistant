// Pure helpers for plugin configuration and source listings — no Vue, no api,
// so the node tests can exercise them directly.

// The generic config form the manifest declares (config_schema): one field per
// schema key, filled from the plugin's current config ('' when unset). Both
// the sources hub (inline form) and the plugin's settings page ride this.
// A `bool` field renders as a switch: its value is the stored one, or the
// schema's `default` when unset — and legacy 'on'/'off' strings stored by the
// old text fields normalize to the switch's truth (empty string counts as
// unset: plugins read `'' or "on"` as the default, the switch must agree).
export function configFields(schema, current = {}) {
  const cur = current || {}
  return Object.fromEntries((schema || []).map((f) => {
    if (f.type === 'bool') {
      const raw = (cur[f.key] === '' || cur[f.key] == null)
        ? (f.default ?? false) : cur[f.key]
      if (typeof raw === 'string')
        return [f.key, !['off', '0', 'false', 'no', 'n'].includes(raw.trim().toLowerCase())]
      return [f.key, !!raw]
    }
    return [f.key, cur[f.key] ?? '']
  }))
}

// Plugins that may be offered as sources: everything except those that
// declared `capabilities.browse: false` (the core resolves the declaration
// into `navigable`; the rule is by declaration, never by name).
export function navigablePlugins(list) {
  return (list || []).filter((p) => p.navigable !== false)
}

// The <router>/status login convention (docs/plugins.md): a plugin with its
// own router gets the «Sign in» section by convention, but a plugin WITHOUT a
// session to log into (va-pluto: the account adds nothing here) declares
// `login: false` in its /status and the section disappears whole — no dead
// button dying in a bare 405 (owner capture, 20-dic). Only the literal false
// hides: absent or true keeps the current behavior (va-tve/va-yt untouched),
// and false rules over every other key the status carries (logged, logged_in…).
export function loginSupported(status) {
  return !(status && status.login === false)
}

// Device-flow pairing (va-yt, va-3cat): while the code is on screen the
// plugin's /status keeps answering `pending` with the `code` the user is
// typing on their phone. The screen that offered the code polls until the
// flow lands, so nobody has to refresh the page when 3Cat says «connectat».
export function flowPending(status) {
  return !!status && status.state === 'pending' && !!status.code
}
