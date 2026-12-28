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
  ['guerra', 'belica'],
  ['politics', 'politica'],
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
  ['news', 'noticias'],
  ['asuntos publicos', 'noticias'],
  ['entertainment', 'entretenimiento'],
  ['lifestyle', 'entretenimiento'],
  ['travel', 'viajes'],
  ['food', 'cocina'],
  ['musical', 'musica'],
  ['telerrealidad', 'reality'],
  ['short', 'cortos'],
  ['shorts', 'cortos'],
  ['cortometraje', 'cortos'],
  ['mini series', 'miniserie'],
  ['miniseries', 'miniserie'],
  ['science', 'ciencia'],
  ['ninos', 'infantil'],
  ['preescolar', 'infantil'],
  ['bebes', 'infantil'],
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
  // the canonical fold first (the badge «Infantil» honours a row tagged
  // «Kids + Family» or «Dibujos animados»→Animación), the token match as
  // fallback for filters that aren't in the table
  return selected.every((s) => gs.some((g) => canonicalOf(g).includes(s) || genreMatch(s, g)))
}

/** the page-wide cut: keep the rows the badges honour (AND: every selected
    genre must find its match in the row, like Plex's own multi-genre) */
export function filterRows(items, selected, trusted = false) {
  const list = items || []
  if (!(selected || []).length) return [...list]
  return list.filter((r) => genreKeep(r, selected, trusted))
}

// --- the canonical taxonomy (owner, 28-dic: «Family», «Familia», «Kids»,
// «Kids + Family», «Dibujos animados»… was much tag and little filter).
// Every concept gets ONE chip in the UI language; the table folds the raw
// Plex tags of every library (each library speaks the language it was born
// in) into it. A raw tag may feed several concepts — «Kids + Family» is
// infantil AND familiar, «Sci-Fi & Fantasy» is both — and a concept whose
// tag is wholly inside another's (ciencia ⊂ ciencia ficción) steps aside.
// The keys are the normalized Spanish names, so a selected key drops into
// genreMatch above without extra translation: the aliases do the rest.
export const CANON = [
  { k: 'accion', es: 'Acción', en: 'Action', syn: ['accion', 'action'] },
  { k: 'aventura', es: 'Aventura', en: 'Adventure', syn: ['aventura', 'adventure'] },
  { k: 'animacion', es: 'Animación', en: 'Animation', syn: ['animacion', 'animation', 'dibujos animados'] },
  { k: 'infantil', es: 'Infantil', en: 'Kids', syn: ['infantil', 'kids', 'children', 'ninos', 'preescolar', 'bebes'] },
  { k: 'familiar', es: 'Familiar', en: 'Family', syn: ['familiar', 'familia', 'family'] },
  { k: 'anime', es: 'Anime', en: 'Anime', syn: ['anime'] },
  { k: 'ciencia ficcion', es: 'Ciencia ficción', en: 'Sci-Fi', syn: ['ciencia ficcion', 'science fiction', 'sci fi', 'scifi'] },
  { k: 'fantasia', es: 'Fantasía', en: 'Fantasy', syn: ['fantasia', 'fantasy'] },
  { k: 'comedia', es: 'Comedia', en: 'Comedy', syn: ['comedia', 'comedy'] },
  { k: 'crimen', es: 'Crimen', en: 'Crime', syn: ['crimen', 'crime'] },
  { k: 'documental', es: 'Documental', en: 'Documentary', syn: ['documental', 'documentary', 'documentales'] },
  { k: 'drama', es: 'Drama', en: 'Drama', syn: ['drama'] },
  { k: 'historia', es: 'Historia', en: 'History', syn: ['historia', 'history'] },
  { k: 'ciencia', es: 'Ciencia', en: 'Science', syn: ['ciencia', 'science'] },
  { k: 'misterio', es: 'Misterio', en: 'Mystery', syn: ['misterio', 'mystery'] },
  { k: 'romance', es: 'Romance', en: 'Romance', syn: ['romance'] },
  { k: 'suspense', es: 'Suspense', en: 'Thriller', syn: ['suspense', 'thriller'] },
  { k: 'terror', es: 'Terror', en: 'Horror', syn: ['terror', 'horror'] },
  { k: 'belica', es: 'Bélica', en: 'War', syn: ['belica', 'war', 'guerra'] },
  { k: 'politica', es: 'Política', en: 'Politics', syn: ['politica', 'politics'] },
  { k: 'musica', es: 'Música', en: 'Music', syn: ['musica', 'music', 'musical'] },
  { k: 'deportes', es: 'Deportes', en: 'Sports', syn: ['deportes', 'deporte', 'sport', 'sports'] },
  { k: 'biografia', es: 'Biografía', en: 'Biography', syn: ['biografia', 'biography'] },
  { k: 'oeste', es: 'Western', en: 'Western', syn: ['oeste', 'western'] },
  { k: 'cortos', es: 'Cortos', en: 'Shorts', syn: ['corto', 'cortos', 'cortometraje', 'short', 'shorts'] },
  { k: 'noticias', es: 'Noticias', en: 'News', syn: ['noticias', 'news', 'asuntos publicos'] },
  { k: 'reality', es: 'Reality', en: 'Reality', syn: ['reality', 'telerrealidad', 'reality show', 'game show', 'concurso', 'concursos'] },
  { k: 'cocina', es: 'Cocina', en: 'Food', syn: ['cocina', 'food', 'gastronomia'] },
  { k: 'viajes', es: 'Viajes', en: 'Travel', syn: ['viajes', 'travel'] },
  { k: 'entretenimiento', es: 'Entretenimiento', en: 'Entertainment', syn: ['entretenimiento', 'entertainment', 'lifestyle'] },
  { k: 'miniserie', es: 'Miniserie', en: 'Miniseries', syn: ['miniserie', 'miniseries', 'mini series', 'mini serie'] },
  { k: 'artes marciales', es: 'Artes marciales', en: 'Martial arts', syn: ['artes marciales', 'martial arts'] },
  { k: 'indie', es: 'Indie', en: 'Indie', syn: ['indie'] },
]

/** lowercase, no accents, no symbols, stop-words out: the yardstick both
    sides of the fold are measured with (tokens() above adds the aliases —
    this one must stay raw, it IS the alias input) */
function normWords(s) {
  return ` ${String(s ?? '').toLowerCase().normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, ' ')
    .trim().replace(/\s+/g, ' ')} `
}

/** which canonical concepts does this raw tag feed? (whole-word containment,
    so «action» fits «action adventure» — the compound tags split into every
    concept they carry; a concept whose tag sits wholly inside another hit's
    is that compound's shadow and steps aside: «ciencia ficcion» is not also
    «ciencia») */
export function canonicalOf(raw) {
  const t = normWords(raw)          // wrapped in spaces: whole-word yardstick
  if (!t.trim()) return []
  const hits = []
  for (const c of CANON) {
    const s = c.syn.find((x) => t === x || t.includes(` ${x} `))
    if (s) hits.push({ k: c.k, w: s.split(' ') })
  }
  return [...new Set(hits
    .filter((h) => !hits.some((o) => o.k !== h.k
      && h.w.length < o.w.length && h.w.every((w) => o.w.includes(w))))
    .map((h) => h.k))]
}

/** a selected filter value (canonical key from the UI, or a raw title from
    an old pasted link) → its canonical key(s); unknown values ride along */
export function toCanonical(list) {
  const out = []
  for (const g of list || []) {
    if (CANON.some((c) => c.k === g)) out.push(g)
    else {
      const ks = canonicalOf(g)
      out.push(...(ks.length ? ks : [g]))
    }
  }
  return [...new Set(out)]
}
