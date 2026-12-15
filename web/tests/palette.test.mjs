// The palette's keyboard model, driven without a DOM (the project carries
// no DOM runner): buildRows is what the arrows walk, moveSel is the arrow
// itself, and the history helpers are the «recent searches» the palette
// persists. Run with: npm test (from web/).
import test from 'node:test'
import assert from 'node:assert/strict'
import { buildRows, moveSel, passes, pushHistory, removeHistory,
         rowClass, splitLocal } from '../src/lib/palette.js'

const movie = { kind: 'movie', title: 'Sonic', year: 2024 }
const show = { kind: 'show', title: 'Loki' }
const airing = { kind: 'airing', title: 'Telediario', channel: 'La 1' }
const tmdbMovie = { kind: 'movie', tmdb_id: 1, title: 'Mufasa' }
const tmdbTv = { kind: 'tv', tmdb_id: 2, title: 'The Last of Us' }
const pluginGroup = { provider: 'tve_live', title: 'RTVE Play · Live TV',
                      items: [{ ref: 'live:la-1', title: 'La 1', live: true },
                              { ref: 'vod:9', title: 'Muyeres' }] }

test('no query: chips, then recents, then pages', () => {
  const rows = buildRows({ query: '', recent: ['sonic', 'loki'] })
  assert.deepEqual(rows.slice(0, 5).map((r) => r.type),
                   ['chip', 'chip', 'chip', 'chip', 'chip'])
  assert.deepEqual(rows.slice(5, 7).map((r) => [r.type, r.text]),
                   [['recent', 'sonic'], ['recent', 'loki']])
  assert.equal(rows[7].type, 'page')
  assert.equal(rows[rows.length - 1].to, '/settings')
})

test('a query swaps recents/pages for live results + view-all', () => {
  const rows = buildRows({ query: 'so', library: [movie], tv: [airing],
                           plugins: [pluginGroup], tmdb: [tmdbMovie] })
  const results = rows.filter((r) => r.type === 'result')
  assert.deepEqual(results.map((r) => r.group),
                   ['library', 'tv', 'plugin', 'plugin', 'tmdb'])
  assert.equal(rows[rows.length - 1].type, 'all')   // «ver todos» closes the list
  assert.ok(!rows.some((r) => r.type === 'page'))   // pages only live without a query
})

test('the chips filter what the arrows can reach', () => {
  const all = { query: 'x', library: [movie, show], tv: [airing],
                plugins: [pluginGroup], tmdb: [tmdbMovie, tmdbTv] }
  const groups = (filter) => buildRows({ ...all, filter })
    .filter((r) => r.type === 'result').map((r) => [r.group, r.item.title])
  assert.deepEqual(groups('movie'), [['library', 'Sonic'], ['tmdb', 'Mufasa']])
  assert.deepEqual(groups('show'), [['library', 'Loki'], ['tmdb', 'The Last of Us']])
  // TV = airings + the plugin's live items (the only honest classification)
  assert.deepEqual(groups('tv'), [['tv', 'Telediario'], ['plugin', 'La 1']])
  assert.deepEqual(groups('plugin'), [['plugin', 'La 1'], ['plugin', 'Muyeres']])
})

test('the arrows walk the whole list and wrap', () => {
  const rows = buildRows({ query: '', recent: ['a'] })
  const len = rows.length
  let i = -1
  i = moveSel(len, i, 1); assert.equal(i, 0)          // first Down lands on the chips
  i = moveSel(len, i, -1); assert.equal(i, len - 1)   // Up from the top wraps to the end
  i = moveSel(len, i, 1); assert.equal(i, 0)          // Down from the end wraps to the top
  for (let n = 0; n < len; n++) i = moveSel(len, i, 1)
  assert.equal(i, 0)                                  // a full lap is a full lap
  assert.equal(moveSel(0, -1, 1), -1)                 // nothing to walk
})

test('history: newest first, no repeats, capped at six', () => {
  let h = []
  h = pushHistory(h, 'sonic'); h = pushHistory(h, 'loki'); h = pushHistory(h, 'sonic')
  assert.deepEqual(h, ['sonic', 'loki'])              // repeat jumps to the front
  h = pushHistory(h, '  la casa  ')
  assert.deepEqual(h, ['la casa', 'sonic', 'loki'])   // trimmed, deduped
  for (const q of ['a', 'b', 'c', 'd', 'e', 'f', 'g']) h = pushHistory(h, q)
  assert.equal(h.length, 6)
  assert.equal(h[0], 'g')
  h = pushHistory(h, '   ')                           // blank queries never enter
  assert.equal(h.length, 6)
  assert.deepEqual(removeHistory(h, 'f'), h.filter((x) => x !== 'f'))
})

test('splitLocal separates the guide from the libraries', () => {
  const { library, tv } = splitLocal([movie, airing, show])
  assert.deepEqual(library.map((x) => x.title), ['Sonic', 'Loki'])
  assert.deepEqual(tv.map((x) => x.title), ['Telediario'])
})

test('rowClass and passes: the honesty rule', () => {
  assert.deepEqual(rowClass('library', movie), ['movie'])
  assert.deepEqual(rowClass('tmdb', tmdbTv), ['show'])
  // a live plugin item is a broadcast AND plugin content: two chips, one row
  assert.deepEqual(rowClass('plugin', { live: true }), ['tv', 'plugin'])
  assert.deepEqual(rowClass('plugin', {}), ['plugin'])   // unclassifiable: Plugins only
  assert.ok(passes('all', ['anything']))
  assert.ok(passes('tv', ['tv', 'plugin']))
  assert.ok(!passes('movie', ['plugin']))
})
