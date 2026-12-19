// The Movies/Series filter state rides the route query so F5 and pasted
// links paint the same grid (owner, 19-dic). These pin the round trip: the
// cumulative source sets, the genre list, favorites, and the old
// single-source links that must keep painting what they always painted.
import test from 'node:test'
import assert from 'node:assert/strict'
import { parseFilterQuery, buildFilterQuery } from '../src/lib/filters.js'

test('empty query: nothing selected, favorites off', () => {
  const f = parseFilterQuery({})
  assert.deepEqual([...f.libs], [])
  assert.deepEqual([...f.plugins], [])
  assert.deepEqual(f.genres, [])
  assert.equal(f.fav, false)
})

test('the multi-select lists round trip through the query', () => {
  const state = { libs: new Set([3, 7]), plugins: new Set(['pluto_movies', 'tve_docs']),
                  genres: ['Terror', 'Comedia'], fav: true }
  const q = buildFilterQuery(state)
  assert.deepEqual(q, { libs: '3,7', plugins: 'pluto_movies,tve_docs',
                        genre: 'Terror,Comedia', fav: '1' })
  const back = parseFilterQuery(q)
  assert.deepEqual([...back.libs].sort(), [3, 7])
  assert.deepEqual([...back.plugins].sort(), ['pluto_movies', 'tve_docs'])
  assert.deepEqual(back.genres, ['Terror', 'Comedia'])
  assert.equal(back.fav, true)
})

test('empty filters are not written to the query at all', () => {
  assert.deepEqual(buildFilterQuery({ libs: new Set(), plugins: new Set(),
                                      genres: [], fav: false }), {})
})

test('the old single-source links still paint what they painted', () => {
  const lib = parseFilterQuery({ lib: '4' })
  assert.deepEqual([...lib.libs], [4])
  const plug = parseFilterQuery({ plugin: 'pluto_movies' })
  assert.deepEqual([...plug.plugins], ['pluto_movies'])
})

test('junk stays out: names, zeros and blanks never enter the sets', () => {
  const f = parseFilterQuery({ libs: '3,zero,,7', plugins: ' ok , ', genre: ' , ' })
  assert.deepEqual([...f.libs], [3, 7])
  assert.deepEqual([...f.plugins], ['ok'])
  assert.deepEqual(f.genres, [])
})
