// The plugin-icon index, driven without a DOM (the project carries no DOM
// runner): a plugin's brand lives in its own package and the server answers
// GET /api/plugins/{id}/icon; the index is the core's ONLY way to a plugin's
// face — by plugin id, by one of its provider ids, or by display name (what
// a discover badge receives as source_name). A plugin that ships no icon is
// absent: lookup answers '' (no URL), and the view rides the neutral glyph.
// Run with: npm test (from web/). The freshness store (createIconStore) is
// driven with a fake clock and a fake api: no DOM, no network either.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createIconStore, indexPluginIcons, lookupIcon } from '../src/lib/pluginIcons.js'

const ICON = '/api/plugins/va_tve/icon'

test('the index answers by plugin id, provider id and display name', () => {
  const idx = indexPluginIcons([
    { id: 'va_tve', name: 'RTVE Play', icon: ICON,
      providers: ['tve_live', 'tve_movies'] },
  ])
  assert.equal(lookupIcon(idx, 'va_tve'), ICON)
  assert.equal(lookupIcon(idx, 'tve_live'), ICON)
  assert.equal(lookupIcon(idx, 'tve_movies'), ICON)
  assert.equal(lookupIcon(idx, '', 'RTVE Play'), ICON)
})

test('handles are normalized: case and stray spaces are the same key', () => {
  const idx = indexPluginIcons([{ id: 'Va_TVE', name: ' RTVE Play ', icon: ICON }])
  assert.equal(lookupIcon(idx, 'va_tve'), ICON)
  assert.equal(lookupIcon(idx, 'VA_TVE'), ICON)
  assert.equal(lookupIcon(idx, '', 'rtve play'), ICON)
})

test('the exact handle wins over the display name', () => {
  const idx = indexPluginIcons([
    { id: 'va_tve', name: 'RTVE Play', icon: ICON, providers: ['tve_live'] },
    { id: 'other', name: 'Other', icon: '/api/plugins/other/icon',
      providers: ['tve_live'] },   // pathological: two plugins claim a provider
  ])
  assert.equal(lookupIcon(idx, 'other', 'RTVE Play'), '/api/plugins/other/icon')
  assert.equal(lookupIcon(idx, 'va_tve', ''), ICON)
})

test('no icon → no URL: the puzzle stays, nothing is invented', () => {
  const idx = indexPluginIcons([
    { id: 'plain', name: 'Plain Plugin', icon: '', providers: ['plain_tv'] },
    { id: 'none', name: 'No Field', providers: [] },
  ])
  assert.equal(lookupIcon(idx, 'plain'), '')
  assert.equal(lookupIcon(idx, 'plain_tv'), '')
  assert.equal(lookupIcon(idx, '', 'Plain Plugin'), '')
  assert.equal(lookupIcon(idx, 'none', 'No Field'), '')
})

test('unknown sources resolve to nothing — never a guessed brand', () => {
  const idx = indexPluginIcons([
    { id: 'va_tve', name: 'RTVE Play', icon: ICON, providers: ['tve_live'] },
  ])
  assert.equal(lookupIcon(idx, 'plex'), '')
  assert.equal(lookupIcon(idx, '', 'Dispatcharr'), '')
  assert.equal(lookupIcon(idx), '')
  assert.equal(lookupIcon(indexPluginIcons(null), 'va_tve'), '')
  assert.equal(lookupIcon(indexPluginIcons([]), 'va_tve'), '')
})

// ---- the freshness store: a plugin installed while the page is open must
// not stay a puzzle until the next reload -------------------------------------

const YT = { id: 'vass-youtube', name: 'YouTube', icon: '/api/plugins/vass-youtube/icon',
             providers: ['youtube', 'youtube_live'] }

function fakeStore(lists, start = 0) {
  // lists: the answers the fake api hands out, one per fetch; clock: manual
  let t = start, calls = 0
  const store = createIconStore({
    fetchList: () => Promise.resolve(lists[calls++]),
    now: () => t,
    ttl: 60_000,
  })
  return { store, tick: (ms) => { t += ms }, calls: () => calls }
}

test('the store fetches once and answers through its index', async () => {
  const { store, calls } = fakeStore([[{ id: 'va_tve', name: 'RTVE Play', icon: ICON }]])
  await store.ensure()
  assert.equal(lookupIcon(store.index(), 'va_tve'), ICON)
  await store.ensure()
  assert.equal(calls(), 1)          // inside the TTL: no second fetch
})

test('ensure refetches when the answer ages past the TTL', async () => {
  const { store, tick, calls } = fakeStore([[], [YT]])
  await store.ensure()
  assert.equal(lookupIcon(store.index(), 'youtube'), '')   // not installed yet
  tick(60_001)
  await store.ensure()
  assert.equal(calls(), 2)
  assert.equal(lookupIcon(store.index(), 'youtube'), YT.icon)  // the puzzle dies
})

test('prime feeds the store with a list a view already has — and counts as fresh', async () => {
  const { store, tick, calls } = fakeStore([[]])
  await store.ensure()
  store.prime([YT])
  assert.equal(lookupIcon(store.index(), 'vass-youtube'), YT.icon)
  tick(30_000)
  await store.ensure()
  assert.equal(calls(), 1)          // the prime reset the clock
})

test('a failed fetch keeps the old index and the next ensure retries', async () => {
  let t = 0, n = 0
  const store = createIconStore({
    fetchList: () => {
      n++
      if (n === 1) return Promise.resolve([])              // cold: nothing yet
      if (n === 2 || n === 3) return Promise.reject(new Error('api down'))
      return Promise.resolve([YT])                          // finally answers
    },
    now: () => t, ttl: 60_000,
  })
  await store.ensure()                       // cold: empty answer
  t = 60_001
  await store.ensure()                       // boom: old index survives
  assert.equal(lookupIcon(store.index(), 'youtube'), '')
  t = 60_002
  await store.ensure()                       // boom again: still retryable
  t = 60_003
  await store.ensure()                       // finally answers
  assert.equal(lookupIcon(store.index(), 'youtube'), YT.icon)
})

test('onChange notifies subscribers with every fresh index', async () => {
  const { store } = fakeStore([[YT]])
  const seen = []
  const off = store.onChange((idx) => seen.push(lookupIcon(idx, 'youtube')))
  await store.ensure()
  store.prime([])
  off()
  store.prime([YT])                          // unsubscribed: not seen
  assert.deepEqual(seen, [YT.icon, ''])
})
