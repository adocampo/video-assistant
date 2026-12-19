// The paging UX of plugin grids belongs to the house (owner, 19-dic): the
// plugin only declares offset, the SPA chains pages itself. These are the
// pure rules the views ride: the weave that mixes plugin sources with the
// native libraries, the zero-duplicate merge between pages, honest pacing,
// the fallback-only button and the per-provider timeout.
import test from 'node:test'
import assert from 'node:assert/strict'
import { interleave, freshItems, pageMore, showFallbackButton,
         withTimeout, searchMixesPlugins } from '../src/lib/mixgrid.js'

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

// the view's search box sweeps the plugins under the same conditions as the
// default grid (owner, 19-dic): only with no provider filter of any kind
test('the search box fans out to plugins with nothing filtered', () => {
  assert.equal(searchMixesPlugins({}), true)
  assert.equal(searchMixesPlugins({ activePlugin: null, activeLib: null,
                                   genres: [], favOnly: false }), true)
})

test('any provider filter keeps the search narrow', () => {
  // a plugin provider answers the box on its own
  assert.equal(searchMixesPlugins({ activePlugin: 'pluto_movies' }), false)
  // a native library: plugin rows don't live in it
  assert.equal(searchMixesPlugins({ activeLib: 3 }), false)
  // genres are Plex's business: a plugin can't honour them
  assert.equal(searchMixesPlugins({ genres: ['Terror'] }), false)
  // favorites are a local view
  assert.equal(searchMixesPlugins({ favOnly: true }), false)
})
