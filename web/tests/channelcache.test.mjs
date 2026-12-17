// La caché de estado de canal (lib/channelcache): las páginas ya acumuladas
// y el scroll donde el usuario lo dejó, para volver de un vídeo sin recargar
// desde cero. Memoria de la página: un F5 empieza honradamente de cero.
import test from 'node:test'
import assert from 'node:assert/strict'
import { cacheKey, channelCache, createChannelCache, sectionCache } from '../src/lib/channelcache.js'

test('cacheKey: a channel is its plugin, provider and ref', () => {
  assert.equal(cacheKey('vass-youtube', 'youtube', 'ch:UC1'),
               'vass-youtube|youtube|ch:UC1')
  assert.notEqual(cacheKey('a', 'p', 'ch:1'), cacheKey('a', 'p', 'ch:2'))
  assert.notEqual(cacheKey('a', 'p', 'ch:1'), cacheKey('b', 'p', 'ch:1'))
})

test('channelCache: put/get, the recent use survives, the cap evicts the oldest', () => {
  const c = createChannelCache({ max: 3 })
  c.put('a', { detail: { n: 1 } })
  c.put('b', { detail: { n: 2 } })
  c.put('c', { detail: { n: 3 } })
  assert.equal(c.get('a').data.detail.n, 1)     // touch: a becomes the newest
  c.put('d', { detail: { n: 4 } })              // evicts b (least recently used)
  assert.equal(c.get('b'), null)
  assert.equal(c.size(), 3)
  assert.equal(c.get('a').data.detail.n, 1)
  assert.equal(c.get('c').data.detail.n, 3)
  assert.equal(c.get('d').data.detail.n, 4)
  c.clear()
  assert.equal(c.size(), 0)
  assert.equal(c.get('a'), null)
})

test('channelCache: a put over the same key replaces the state, not duplicates it', () => {
  const c = createChannelCache()
  c.put('k', { detail: {}, epPages: 0, scroll: 0 })
  c.put('k', { detail: {}, epPages: 2, scroll: 4000 })
  assert.equal(c.size(), 1)
  assert.equal(c.get('k').data.epPages, 2)
  assert.equal(c.get('k').data.scroll, 4000)
})

test('sectionCache: la misma LRU para los apartados, y no pisa la de canal', () => {
  // «Ver más tarde» acumula páginas igual que un canal: misma factoría,
  // instancia aparte — una no puede desalojar a la otra
  const key = cacheKey('vass-youtube', 'youtube', 'wlater')
  assert.equal(key, 'vass-youtube|youtube|wlater')
  sectionCache.put(key, { items: [1, 2, 3], fetched: 3, more: true, scroll: 0 })
  assert.equal(channelCache.get(key), null)
  assert.equal(sectionCache.get(key).data.items.length, 3)
  sectionCache.clear()
})
