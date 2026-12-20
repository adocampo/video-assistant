// The genre badges filter EVERY source (owner, 20-dic): native libraries ask
// Plex by key, and the plugin rows are cut by the house with the same rules
// the palette dedupes titles with — normalized (lowercase, no accents, no
// symbols), token by token, empties dropped — plus a small translation table
// for the pairs that never share a token (Acción/Action, Terror/Horror).
// «Acción» is «Acción y aventuras» to Pluto and «Action» to an English shelf:
// names casan por normalizado. And the honesty rule: a row with no genre data
// NEVER enters a genre-filtered grid — better out than lying — unless the
// provider filtered at the source (genre_filtered: its word is the truth).

// empties that name no genre (the palette's stop-list, genre-sized)
const STOP = new Set(['y', 'e', 'o', 'a', 'de', 'del', 'la', 'el', 'los', 'las',
                      'and', 'of', 'the', 'en', 'con', 'with'])

// normalized form → canonical normalized form. Whole-string pairs (multi-word
// first so «science fiction» wins before a lone word could).
const ALIASES = [
  ['science fiction', 'ciencia ficcion'],
  ['martial arts', 'artes marciales'],
  ['sci fi', 'ciencia ficcion'],
  ['scifi', 'ciencia ficcion'],
  ['action', 'accion'],
  ['adventure', 'aventura'],
  ['horror', 'terror'],
  ['animation', 'animacion'],
  ['documentary', 'documental'],
  ['war', 'belica'],
  ['fantasy', 'fantasia'],
  ['comedy', 'comedia'],
  ['biography', 'biografia'],
  ['sports', 'deportes'],
  ['sport', 'deportes'],
  ['western', 'oeste'],
  ['history', 'historia'],
  ['historico', 'historia'],
  ['music', 'musica'],
  ['mystery', 'misterio'],
  ['crime', 'crimen'],
  ['family', 'familiar'],
  ['kids', 'infantil'],
  ['children', 'infantil'],
  ['thriller', 'suspense'],
]

/** normalized, aliased, plural-trimmed tokens of a genre name */
function tokens(s) {
  let t = ` ${String(s ?? '').toLowerCase().normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, ' ')
    .trim().replace(/\s+/g, ' ')} `
  for (const [from, to] of ALIASES)
    t = t.split(` ${from} `).join(` ${to} `)
  return t.trim().split(' ')
    .filter((w) => w && !STOP.has(w))
    .map((w) => (w.length > 3 && w.endsWith('s') ? w.slice(0, -1) : w))
}

/** one selected genre vs one row genre: containment either way, so the badge
    «Acción» fits the row «Acción y aventuras» and the badge «Acción y
    Aventura» fits a plain «Acción» row. No tokens on either side: no match. */
export function genreMatch(selected, rowGenre) {
  const a = tokens(selected)
  const b = tokens(rowGenre)
  if (!a.length || !b.length) return false
  const sub = (x, y) => x.every((w) => y.includes(w))
  return sub(a, b) || sub(b, a)
}

/** the genre names a row announces: `genres[]` (the usual), a loose `genre`,
    or the portal's `category` (Pluto channels). [] = the row says nothing. */
export function itemGenres(row) {
  const out = []
  for (const k of ['genres', 'genre', 'category']) {
    const v = row?.[k]
    if (Array.isArray(v)) out.push(...v)
    else if (v !== null && v !== undefined && v !== '') out.push(v)
  }
  return out.map((x) => String(x)).filter((x) => x.trim())
}

/** does this row survive the genre badges? with no badge on, every row rides.
    A row that announces no genre is out — unless the provider filtered at the
    source (`trusted`: genre_filtered from the core, the provider's own promise). */
export function genreKeep(row, selected, trusted = false) {
  if (!(selected || []).length) return true
  const gs = itemGenres(row)
  if (!gs.length) return !!trusted
  return selected.every((s) => gs.some((g) => genreMatch(s, g)))
}

/** the page-wide cut: keep the rows the badges honour (AND: every selected
    genre must find its match in the row, like Plex's own multi-genre) */
export function filterRows(items, selected, trusted = false) {
  const list = items || []
  if (!(selected || []).length) return [...list]
  return list.filter((r) => genreKeep(r, selected, trusted))
}
