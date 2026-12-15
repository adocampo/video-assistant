// The person card's filmography: one look — a grid of big posters ordered
// by the calendar (the endpoint already rides them that way) — and two
// in-memory filters the view asks about here, kept pure so the node tests
// can drive them without a DOM. The maps the grid paints with live here too.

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

// the kind filter's three stops: everything, or one kind alone
export const KINDS = ['all', 'tv', 'movie']

// The grid's rows after the two chips: `inLibrary` keeps only the titles the
// libraries have (any mark counts — green, purple, orange or red: the chip
// says «marked», not «finished»); `kind` is one of KINDS. The order the
// server sent survives untouched — the calendar doesn't get reshuffled here.
export function filterFilmography(film, { inLibrary = false, kind = 'all' } = {}) {
  return (film || []).filter((f) =>
    (!inLibrary || f.in_library) && (kind === 'all' || f.kind === kind))
}
