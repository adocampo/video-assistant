// The person card's filmography grid, driven without a DOM (the project
// carries no DOM runner): one look — big posters in the server's calendar
// order — and two in-memory chips: «in your libraries» (any mark counts) and
// one kind alone. The maps the grid paints with ride along.
// Run with: npm test (from web/).
import test from 'node:test'
import assert from 'node:assert/strict'
import {
  KINDS, STATE, SOURCE, filterFilmography,
} from '../src/lib/personview.js'

const FILM = [
  { tmdb_id: 1, kind: 'movie', in_library: true, state: 'have' },
  { tmdb_id: 2, kind: 'tv', in_library: true, state: 'waiting' },
  { tmdb_id: 3, kind: 'tv', in_library: true, state: 'canceled' },
  { tmdb_id: 4, kind: 'movie', in_library: false, state: null },
  { tmdb_id: 5, kind: 'tv', in_library: false, state: null },
]
const ids = (list) => list.map((f) => f.tmdb_id)

test('no chip: the whole filmography rides in the order it came', () => {
  assert.deepEqual(ids(filterFilmography(FILM)), [1, 2, 3, 4, 5])
  // the calendar the server sent is never reshuffled here
  const dated = [{ year: '2026' }, { year: '2005' }, { year: null }]
  assert.deepEqual(filterFilmography(dated), dated)
})

test('«in your libraries» keeps every marked title — any state counts', () => {
  // green, orange and red are all marks: the chip says «marked», not «done»
  assert.deepEqual(ids(filterFilmography(FILM, { inLibrary: true })), [1, 2, 3])
})

test('the kind chips answer one kind alone', () => {
  assert.deepEqual(ids(filterFilmography(FILM, { kind: 'tv' })), [2, 3, 5])
  assert.deepEqual(ids(filterFilmography(FILM, { kind: 'movie' })), [1, 4])
  assert.deepEqual(KINDS, ['all', 'tv', 'movie'])
})

test('both chips together intersect: marked AND of one kind', () => {
  assert.deepEqual(ids(filterFilmography(FILM, { inLibrary: true, kind: 'tv' })), [2, 3])
  assert.deepEqual(ids(filterFilmography(FILM, { inLibrary: true, kind: 'movie' })), [1])
  // and an honest empty when nothing survives both
  assert.deepEqual(filterFilmography(FILM, { inLibrary: false, kind: 'nobody' }), [])
})

test('a card without a filmography is no crash', () => {
  assert.deepEqual(filterFilmography(undefined), [])
  assert.deepEqual(filterFilmography(null), [])
})

test('the four state words wear their colors and icons', () => {
  // the same words the server paints (and the honest green of "it's there")
  assert.deepEqual(Object.keys(STATE), ['have', 'partial', 'waiting', 'canceled'])
  assert.equal(STATE.have.color, '#4caf50')      // green
  assert.equal(STATE.partial.color, '#7c4dff')   // purple
  assert.equal(STATE.waiting.color, '#ff9800')   // orange
  assert.equal(STATE.canceled.color, '#ef5350')  // red
  for (const s of Object.values(STATE)) {
    assert.match(s.icon, /^mdi-/)
  }
  // what can't be computed isn't painted: null (or an unknown word) is no mark
  assert.equal(STATE[null], undefined)
  assert.equal(STATE['maybe'], undefined)
})

test('the source badge only rides the three handles SourceIcon knows', () => {
  assert.deepEqual(SOURCE, { plex: 'plex', vod: 'dispatcharr', local: 'local' })
  assert.equal(SOURCE[null], undefined)
  assert.equal(SOURCE['nobody'], undefined)
})
