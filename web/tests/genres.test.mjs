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
