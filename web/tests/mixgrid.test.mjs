// The paging UX of plugin grids belongs to the house (owner, 19-dic): the
// plugin only declares offset, the SPA chains pages itself. These are the
// pure rules the views ride: the weave that mixes plugin sources with the
// native libraries, the zero-duplicate merge between pages, honest pacing,
// the fallback-only button and the per-provider timeout.
import test from 'node:test'
import assert from 'node:assert/strict'
import { interleave, freshItems, pageMore, showFallbackButton,
         withTimeout, pluginRound, nativeInPlay } from '../src/lib/mixgrid.js'

const keyOf = (it) => it.k

test('interleave weaves sources round-robin, each keeping its own order', () => {
  const a = ['a1', 'a2', 'a3']
  const b = ['b1', 'b2']
  assert.deepEqual(interleave([a, b]), ['a1', 'b1', 'a2', 'b2', 'a3'])
})

test('interleave with three sources (native + two plugins) stays even', () => {
  const out = interleave([[1, 4, 7], [2, 5, 8], [3, 6, 9]])
  assert.deepEqual(out, [1, 2, 3, 4, 5, 6, 7, 8, 9])
})

test('interleave skips empty sources and survives empties', () => {
  assert.deepEqual(interleave([[], ['x'], []]), ['x'])
  assert.deepEqual(interleave([]), [])
  assert.deepEqual(interleave(null), [])
})

test('a page that repeats rows appends zero duplicates', () => {
  const grid = [{ k: 'p:1' }, { k: 'p:2' }]
  const page = [{ k: 'p:2' }, { k: 'p:3' }, { k: 'p:3' }]
  assert.deepEqual(freshItems(grid, page, keyOf), [{ k: 'p:3' }])
})

test('the first page onto an empty grid arrives whole', () => {
  const page = [{ k: 'a' }, { k: 'b' }]
  assert.deepEqual(freshItems([], page, keyOf), page)
})

test('an empty page ends the source even while `more` promises', () => {
  assert.equal(pageMore({ more: true }, 0), false)   // the lying promise dies
  assert.equal(pageMore({ more: true }, 60), true)
  assert.equal(pageMore({ more: false }, 60), false)
  assert.equal(pageMore(undefined, 10), false)
})

test('the button is a fallback: only without the observer or over a failed page', () => {
  // infinite scroll rules: observer alive, nothing failed → no button
  assert.equal(showFallbackButton({ more: true, failed: false, ioOk: true }), false)
  // a page blew up: the auto-loader retires to a deliberate retry
  assert.equal(showFallbackButton({ more: true, failed: true, ioOk: true }), true)
  // ancient browser without IntersectionObserver: the buttons stand
  assert.equal(showFallbackButton({ more: true, failed: false, ioOk: false }), true)
  // nothing more to chain: no button in any flavour (a provider that doesn't
  // paginate answers more=false — there is no second page to offer)
  assert.equal(showFallbackButton({ more: false, failed: false, ioOk: true }), false)
  assert.equal(showFallbackButton({ more: false, failed: true, ioOk: false }), false)
})

test('withTimeout: a provider that hangs loses at ms and the grid moves on', async () => {
  await assert.rejects(withTimeout(new Promise(() => {}), 10), /timeout/)
})

test('withTimeout: a provider that answers passes through untouched', async () => {
  assert.deepEqual(await withTimeout(Promise.resolve({ items: [1] }), 1000), { items: [1] })
})

test('withTimeout: a provider that fails keeps its own error', async () => {
  await assert.rejects(withTimeout(Promise.reject(new Error('boom')), 1000), /boom/)
})

// the cumulative source badges decide which plugin sources answer the grid
// or the search (owner, 19-dic): the picked ones, or all with nothing picked
const ALL = [{ id: 'plex' }, { id: 'pluto_movies' }, { id: 'tve_docs' }]
test('pluginRound: nothing picked means every navigable of the type', () => {
  assert.deepEqual(pluginRound(ALL, {}), ALL)
  assert.deepEqual(pluginRound(ALL, { selPlugs: [], selLibs: [], genres: [] }), ALL)
})
test('pluginRound: the picked sources answer alone', () => {
  assert.deepEqual(pluginRound(ALL, { selPlugs: ['pluto_movies', 'tve_docs'] }),
                   [{ id: 'pluto_movies' }, { id: 'tve_docs' }])
})
test('pluginRound: only native libraries picked means no plugin source joins',
  () => {
    assert.deepEqual(pluginRound(ALL, { selPlugs: [], selLibs: [3] }), [])
  })
test('pluginRound: a genre filter does NOT bench the plugins (owner, 20-dic): the badges filter them too',
  () => {
    assert.deepEqual(pluginRound(ALL, { selPlugs: ['pluto_movies'], genres: ['Terror'] }),
                     [{ id: 'pluto_movies' }])
    assert.deepEqual(pluginRound(ALL, { genres: ['Terror'] }), ALL)
    // only native libraries picked: still no plugin source (source rule, not genre)
    assert.deepEqual(pluginRound(ALL, { selLibs: [3], genres: ['Terror'] }), [])
  })
test('nativeInPlay: native libraries play unless plugins are picked alone', () => {
  assert.equal(nativeInPlay({}), true)
  assert.equal(nativeInPlay({ selLibs: [3] }), true)
  assert.equal(nativeInPlay({ selPlugs: ['pluto_movies'], selLibs: [3] }), true)
  assert.equal(nativeInPlay({ selPlugs: ['pluto_movies'] }), false)
})
