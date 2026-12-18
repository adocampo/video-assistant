// The pure side of the per-section row actions: which plugins serve the
// mutation endpoint, what the answer means, the exact call the tile makes,
// and which cached section a confirmed change must retire. fetch is stubbed:
// the endpoint mutates a real account, and a test never touches it.
import test from 'node:test'
import assert from 'node:assert/strict'
import { mutationRouters, mutateMessage, canMutate, mutateSectionItem,
         resetMutate, invalidateSection } from '../src/lib/mutate.js'
import { cacheKey, sectionCache } from '../src/lib/channelcache.js'

function stubFetch(handler) {
  const calls = []
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, init })
    const [status, body] = handler(url, init)
    return {
      ok: status >= 200 && status < 300, status,
      headers: { get: () => 'application/json' },
      json: async () => body,
    }
  }
  return calls
}

const PLUGINS = [{ id: 'yt', section_mutations: true, router: '/api/x-yt' }]
const pluginsStub = (url) => (url === '/api/plugins' ? [200, PLUGINS] : null)

test('mutationRouters: only plugins declaring both the flag and a router', () => {
  const list = [
    { id: 'yt', section_mutations: true, router: '/api/x-yt' },
    { id: 'tve', section_mutations: false, router: '/api/x-tve' },
    { id: 'flag-only', section_mutations: true },   // no router: nothing to call
    { id: 'router-only', router: '/api/x-r' },     // no flag: the route isn't there
  ]
  assert.deepEqual(mutationRouters(list), { yt: '/api/x-yt' })
  assert.deepEqual(mutationRouters([]), {})
  assert.deepEqual(mutationRouters(undefined), {})
})

test('mutateMessage: only verified:true is a confirmed change', () => {
  assert.deepEqual(mutateMessage({ verified: true }),
                   { confirmed: true, key: 'mutate.done' })
  assert.deepEqual(mutateMessage({ verified: false }),
                   { confirmed: false, key: 'mutate.stillThere' })
  assert.equal(mutateMessage({ verified: null }).key, 'mutate.sentUnverified')
  assert.equal(mutateMessage({}).key, 'mutate.sentUnverified')  // no key: not confirmed
  assert.equal(mutateMessage(undefined).confirmed, false)
})

test('canMutate / mutateSectionItem: the call rides the plugin router', async () => {
  resetMutate()
  const calls = stubFetch((url, init) => pluginsStub(url)
    || (init?.method === 'POST'
        ? [200, { ok: true, verified: true, section: 'later', ref: 'yt:1',
                  action: 'remove' }]
        : [404, { detail: 'nope' }]))
  assert.equal(await canMutate('yt'), true)
  assert.equal(await canMutate('tve'), false)
  assert.equal(await canMutate(''), false)
  const res = await mutateSectionItem('yt', { section: 'later', ref: 'yt:1',
                                              action: 'remove' })
  assert.equal(res.verified, true)
  const post = calls.find((c) => c.init.method === 'POST')
  assert.equal(post.url, '/api/x-yt/section/mutate')
  // the full shape travels: which apartado, which row, which action — and
  // the UI never dry-runs
  assert.deepEqual(JSON.parse(post.init.body),
                   { section: 'later', ref: 'yt:1', action: 'remove',
                     dry_run: false })
  // dry_run is the test-only door: the shape says so, the view never sets it
  await mutateSectionItem('yt', { section: 'later', ref: 'yt:1',
                                  action: 'remove', dryRun: true })
  assert.deepEqual(JSON.parse(calls.at(-1).init.body).dry_run, true)
})

test('mutateSectionItem: a plugin without the endpoint errors, never a silent miss', async () => {
  // the cache from the test above stands: 'tve' is installed but doesn't serve
  await assert.rejects(() => mutateSectionItem('tve', { section: 'a', ref: 'r',
                                                       action: 'x' }),
                       /section mutations/)
})

test('mutateSectionItem: the plugin reason rides on the error (the view shows it)', async () => {
  resetMutate()
  stubFetch((url) => pluginsStub(url)
    || [502, { detail: 'YouTube rechazó el cambio' }])
  await assert.rejects(() => mutateSectionItem('yt', { section: 'a', ref: 'r',
                                                      action: 'x' }),
                       /YouTube rechazó el cambio/)
})

test('invalidateSection: only the changed apartado goes — an unlike does not stale Suscripciones', () => {
  const liked = cacheKey('yt', 'tube', 'me-gustan')
  const subs = cacheKey('yt', 'tube', 'suscripciones')
  sectionCache.put(liked, { x: 1 })
  sectionCache.put(subs, { x: 2 })
  invalidateSection('yt', 'tube', 'me-gustan')
  assert.equal(sectionCache.get(liked), null)
  assert.notEqual(sectionCache.get(subs), null)   // the rest keeps its memory
  sectionCache.clear()
})
