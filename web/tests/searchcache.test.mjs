// The search cache: the answer a returning /search paints at once, when it is
// considered old, and how the cap evicts. Fake clock, no DOM — same style as
// the rest of the pure libs.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createSearchCache, cacheKey } from '../src/lib/searchcache.js'

function fakeClock(start = 0) {
  let t = start
  return { now: () => t, advance: (ms) => { t += ms } }
}

test('put/get roundtrip: the answer comes back whole', () => {
  const c = createSearchCache({ now: fakeClock().now })
  const data = { items: [{ title: 'Blade Runner' }], tmdb: [], pluginGroups: [] }
  c.put('blade runner', 'es', data)
  const e = c.get('blade runner', 'es')
  assert.ok(e)
  assert.equal(e.data, data)
})

test('the key folds case and surrounding space, but not the language', () => {
  const c = createSearchCache({ now: fakeClock().now })
  c.put('  Blade Runner ', 'es', { items: [1] })
  assert.ok(c.get('blade runner', 'es'), 'trim + lowercase hit')
  assert.equal(c.get('blade runner', 'en'), null, 'another language is another answer')
  assert.equal(cacheKey(' A B ', 'es'), 'es|a b')
})

test('an entry is stale past the window and fresh inside it', () => {
  const clk = fakeClock(1000)
  const c = createSearchCache({ now: clk.now, staleMs: 60_000 })
  c.put('q', '', { items: [] })
  clk.advance(59_000)
  assert.equal(c.isStale(c.get('q')), false)
  clk.advance(2_000)   // 61 s since the answer
  assert.equal(c.isStale(c.get('q')), true)
})

test('isStale on a miss counts as stale (nothing to keep fresh)', () => {
  const c = createSearchCache({ now: fakeClock().now })
  assert.equal(c.isStale(null), true)
})

test('the cap evicts the least recently used query', () => {
  const c = createSearchCache({ now: fakeClock().now, max: 3 })
  c.put('a', '', 1)
  c.put('b', '', 2)
  c.put('c', '', 3)
  c.get('a', '')          // touching a makes b the oldest
  c.put('d', '', 4)       // evicts b
  assert.ok(c.get('a', ''))
  assert.equal(c.get('b', ''), null)
  assert.ok(c.get('c', ''))
  assert.ok(c.get('d', ''))
  assert.equal(c.size(), 3)
})

test('putting the same query again refreshes its timestamp', () => {
  const clk = fakeClock(0)
  const c = createSearchCache({ now: clk.now, staleMs: 100 })
  c.put('q', '', 'old')
  clk.advance(90)
  c.put('q', '', 'new')
  clk.advance(90)         // 90 s since the second put, 180 since the first
  const e = c.get('q', '')
  assert.equal(e.data, 'new')
  assert.equal(c.isStale(e), false)
})

test('clear empties the cache', () => {
  const c = createSearchCache({ now: fakeClock().now })
  c.put('q', '', 1)
  c.clear()
  assert.equal(c.get('q', ''), null)
  assert.equal(c.size(), 0)
})
