// The genre badges filter the plugins too (owner, 20-dic): the house cuts
// plugin rows by the genre field they carry, matching names the way the
// palette dedupes titles — normalized, token-wise — plus the translation
// pairs that never share a token. And the honesty rule: a row with no genre
// data never enters a filtered grid (better out than lying) unless the
// provider filtered at the source. Cases pinned with the REAL genre names
// the portals ship (Pluto «Acción y aventuras», Runtime «Action», RTVE
// «Oeste / Western», Plex «Ciencia ficción» vs Pluto «Sci-Fi y Fantasía»).
import test from 'node:test'
import assert from 'node:assert/strict'
import { genreMatch, itemGenres, genreKeep, filterRows } from '../src/lib/genres.js'

test('genreMatch: same name in any casing/accents', () => {
  assert.ok(genreMatch('Terror', 'Terror'))
  assert.ok(genreMatch('terror', 'TERROR'))
  assert.ok(genreMatch('Acción', 'Accion'))
})

test('genreMatch: the badge fits inside a compound row genre (and back)', () => {
  assert.ok(genreMatch('Acción', 'Acción y aventuras'))
  assert.ok(genreMatch('Aventura', 'Acción y aventuras'))   // plural too
  assert.ok(genreMatch('Acción y Aventura', 'Acción'))      // the other way
  assert.ok(genreMatch('Western', 'Oeste / Western'))
  assert.ok(genreMatch('Ciencia ficción', 'Ciencia Ficción'))
})

test('genreMatch: the translation pairs that share no token', () => {
  assert.ok(genreMatch('Action', 'Acción'))
  assert.ok(genreMatch('Acción', 'Action'))
  assert.ok(genreMatch('Terror', 'Horror'))
  assert.ok(genreMatch('Aventura', 'Adventure'))
  assert.ok(genreMatch('Ciencia ficción', 'Sci-Fi y Fantasía'))
  assert.ok(genreMatch('Ciencia ficción', 'Scifi'))
  assert.ok(genreMatch('Suspense', 'Thriller'))
  assert.ok(genreMatch('Animación', 'Animation'))
})

test('genreMatch: different genres stay apart', () => {
  assert.ok(!genreMatch('Terror', 'Comedia'))
  assert.ok(!genreMatch('Drama', 'Documental'))
  assert.ok(!genreMatch('Acción', 'Fantasía'))
  assert.ok(!genreMatch('Terror', ''))
  assert.ok(!genreMatch('', 'Terror'))
  assert.ok(!genreMatch('y', 'Terror'))   // stop-words alone name nothing
})

test('itemGenres: genres[], a loose genre, or the portal category', () => {
  assert.deepEqual(itemGenres({ genres: ['Terror', 'Culto'] }), ['Terror', 'Culto'])
  assert.deepEqual(itemGenres({ genre: 'Terror' }), ['Terror'])
  assert.deepEqual(itemGenres({ category: 'Cine' }), ['Cine'])
  assert.deepEqual(itemGenres({ genres: ['A'], genre: 'B' }), ['A', 'B'])
  assert.deepEqual(itemGenres({ genres: null, genre: '' }), [])
  assert.deepEqual(itemGenres({}), [])
})

test('genreKeep: no badges on, every row rides', () => {
  assert.ok(genreKeep({ title: 'sin género' }, []))
  assert.ok(genreKeep({ title: 'sin género' }, undefined))
})

test('genreKeep: a row without genre data is OUT — better out than lying', () => {
  assert.ok(!genreKeep({ title: 'sin género' }, ['Terror']))
  assert.ok(!genreKeep({ genres: [] }, ['Terror']))
  assert.ok(!genreKeep({ genres: null }, ['Terror']))
})

test('genreKeep: a provider that filtered at the source keeps its word', () => {
  // genre_filtered: the provider promises these rows ARE the genre, even
  // when the row itself says nothing
  assert.ok(genreKeep({ title: 'sin género' }, ['Terror'], true))
})

test('genreKeep: AND across badges, like Plex multi-genre', () => {
  assert.ok(genreKeep({ genres: ['Acción y aventuras'] }, ['Acción', 'Aventura']))
  assert.ok(!genreKeep({ genres: ['Acción'] }, ['Acción', 'Terror']))
  assert.ok(genreKeep({ genres: ['Terror', 'Culto'] }, ['Terror']))
})

test('filterRows: no badges is a copy; badges cut with the same rules', () => {
  const rows = [
    { title: 'Sustos', genres: ['Terror'] },
    { title: 'Risas', genres: ['Comedia'] },
    { title: 'Mudo' },
    { title: 'Acción pura', genres: ['Acción'] },
  ]
  assert.deepEqual(filterRows(rows, []), rows)
  assert.deepEqual(filterRows(rows, []).length, 4)
  assert.deepEqual(filterRows(rows, ['Terror']).map((r) => r.title), ['Sustos'])
  assert.deepEqual(
    filterRows(rows, ['Terror'], true).map((r) => r.title),
    ['Sustos', 'Mudo'])          // trusted: the silent row survives on the word
  assert.deepEqual(filterRows(null, ['Terror']), [])
})

// --- the canonical taxonomy (owner, 28-dic: «Family», «Familia», «Kids»,
// «Kids + Family», «Dibujos animados»… was much tag and little filter):
// one chip per concept, every language variant and compound tag folded ---
import { canonicalOf, toCanonical } from '../src/lib/genres.js'

test('canonicalOf: the zoo folds into one concept per idea', () => {
  assert.deepEqual(canonicalOf('Familia'), ['familiar'])
  assert.deepEqual(canonicalOf('Family'), ['familiar'])
  assert.deepEqual(canonicalOf('Kids'), ['infantil'])
  assert.deepEqual(canonicalOf('Children'), ['infantil'])
  assert.deepEqual(canonicalOf('Dibujos animados'), ['animacion'])
  assert.deepEqual(canonicalOf('Action'), ['accion'])
  assert.deepEqual(canonicalOf('Documentales'), ['documental'])
  assert.deepEqual(canonicalOf('Telerrealidad'), ['reality'])
  assert.deepEqual(canonicalOf('Asuntos públicos'), ['noticias'])
})

test('canonicalOf: compound tags feed every concept they carry', () => {
  assert.deepEqual(canonicalOf('Kids + Family').sort(), ['familiar', 'infantil'])
  assert.deepEqual(canonicalOf('Acción/Aventura').sort(), ['accion', 'aventura'])
  assert.deepEqual(canonicalOf('Action & Adventure').sort(), ['accion', 'aventura'])
  assert.deepEqual(canonicalOf('Sci-Fi & Fantasy').sort(), ['ciencia ficcion', 'fantasia'])
  assert.deepEqual(canonicalOf('History + Science').sort(), ['ciencia', 'historia'])
  assert.deepEqual(canonicalOf('War & Politics').sort(), ['belica', 'politica'])
})

test('canonicalOf: a concept inside another compound is its shadow, not a hit', () => {
  assert.deepEqual(canonicalOf('Ciencia ficción'), ['ciencia ficcion'])   // not «ciencia»
  assert.deepEqual(canonicalOf('Ciencia y tecnología'), ['ciencia'])
})

test('canonicalOf: unknown tags say nothing (no lying chips)', () => {
  assert.deepEqual(canonicalOf('Película de TV'), [])
  assert.deepEqual(canonicalOf(''), [])
})

test('toCanonical: old pasted links with raw titles ride on the canonical key', () => {
  assert.deepEqual(toCanonical(['Family', 'Dibujos animados']), ['familiar', 'animacion'])
  assert.deepEqual(toCanonical(['infantil']), ['infantil'])
  assert.deepEqual(toCanonical(['Rarezas']), ['Rarezas'])   // unknown rides along
})

test('genreKeep: the canonical badge honours rows tagged in any language', () => {
  assert.ok(genreKeep({ genres: ['Kids & Family'] }, ['infantil']))
  assert.ok(genreKeep({ genres: ['Infantil'] }, ['infantil']))
  assert.ok(genreKeep({ genres: ['Dibujos animados'] }, ['animacion']))
  assert.ok(!genreKeep({ genres: ['Dibujos animados'] }, ['infantil']))
  assert.ok(!genreKeep({ genres: ['Drama'] }, ['infantil']))
})
