// The person card's filmography wears one of two looks, remembered per user
// in the KV prefs (the ride loadUserPrefs/saveUserPrefs already carry): rows
// with their marks, or a grid of big posters. The maps both looks paint with
// live here, not in the .vue, so the node tests can see them without a DOM.
export const VIEWS = ['list', 'grid']

// whatever the prefs answer, the card always knows how to paint it: an
// unknown (or absent) look falls back to the rows
export function normalizeView(v) {
  return VIEWS.includes(v) ? v : 'list'
}

// the four state words the server paints (and the honest green of "it's
// there"); anything else — null included — wears no mark
export const STATE = {
  have: { icon: 'mdi-check-circle', color: '#4caf50' },
  partial: { icon: 'mdi-download', color: '#7c4dff' },
  waiting: { icon: 'mdi-hourglass-top', color: '#ff9800' },
  canceled: { icon: 'mdi-close-octagon', color: '#ef5350' },
}

// the source badge a library copy wears (the SourceIcon handles)
export const SOURCE = { plex: 'plex', vod: 'dispatcharr', local: 'local' }
