// The pure side of «Dejar de seguir»: which plugins declare the endpoint,
// what the answer means, the exact call the button makes, and which cached
// sections a confirmed goodbye must retire. fetch is stubbed: the endpoint
// mutates a real account, and a test never touches it.
import test from 'node:test'
import assert from 'node:assert/strict'
import { unsubRouters, unsubMessage, canUnsubscribe, unsubscribeChannel,
         resetUnsub, invalidateSections } from '../src/lib/unsub.js'
import { sectionCache } from '../src/lib/channelcache.js'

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

const PLUGINS = [{ id: 'yt', unsubscribe: true, router: '/api/x-yt' }]
const pluginsStub = (url) => (url === '/api/plugins' ? [200, PLUGINS] : null)

test('unsubRouters: only plugins declaring both the flag and a router', () => {
  const list = [
    { id: 'yt', unsubscribe: true, router: '/api/x-yt' },
    { id: 'tve', unsubscribe: false, router: '/api/x-tve' },
    { id: 'flag-only', unsubscribe: true },        // no router: nothing to call
    { id: 'router-only', router: '/api/x-r' },    // no flag: the route isn't there
  ]
  assert.deepEqual(unsubRouters(list), { yt: '/api/x-yt' })
  assert.deepEqual(unsubRouters([]), {})
  assert.deepEqual(unsubRouters(undefined), {})
})

test('unsubMessage: only verified:true is a confirmed goodbye', () => {
  assert.deepEqual(unsubMessage({ verified: true }),
                   { confirmed: true, key: 'unsub.done' })
  assert.deepEqual(unsubMessage({ verified: false }),
                   { confirmed: false, key: 'unsub.stillListed' })
  assert.equal(unsubMessage({ verified: null }).key, 'unsub.sentUnverified')
  assert.equal(unsubMessage({}).key, 'unsub.sentUnverified')  // no key: not confirmed
  assert.equal(unsubMessage(undefined).confirmed, false)
})

test('canUnsubscribe / unsubscribeChannel: the call rides the plugin router', async () => {
  resetUnsub()
  const calls = stubFetch((url, init) => pluginsStub(url)
    || (init?.method === 'POST'
        ? [200, { ok: true, verified: true, channel: 'ch:UC1', name: 'Alán' }]
        : [404, { detail: 'nope' }]))
  assert.equal(await canUnsubscribe('yt'), true)
  assert.equal(await canUnsubscribe('tve'), false)
  assert.equal(await canUnsubscribe(''), false)
  const res = await unsubscribeChannel('yt', 'ch:UC1')
  assert.equal(res.verified, true)
  const post = calls.find((c) => c.init.method === 'POST')
  assert.equal(post.url, '/api/x-yt/unsubscribe')
  assert.deepEqual(JSON.parse(post.init.body), { channel: 'ch:UC1', dry_run: false })
  // dry_run is the test-only door: the shape says so, the view never sets it
  await unsubscribeChannel('yt', 'ch:UC1', { dryRun: true })
  assert.deepEqual(JSON.parse(calls.at(-1).init.body), { channel: 'ch:UC1', dry_run: true })
})

test('unsubscribeChannel: a plugin without the endpoint errors, never a silent miss', async () => {
  // the cache from the test above stands: 'tve' is installed but doesn't serve
  await assert.rejects(() => unsubscribeChannel('tve', 'ch:UC1'), /unsubscribe/)
})

test('unsubscribeChannel: the plugin reason rides on the error (the view shows it)', async () => {
  resetUnsub()
  stubFetch((url) => pluginsStub(url)
    || [502, { detail: 'YouTube no ha completado la baja: STATUS_FAILED' }])
  await assert.rejects(() => unsubscribeChannel('yt', 'ch:UC1'),
                       /YouTube no ha completado la baja/)
})

test('invalidateSections: the whole family of the provider goes, the rest stands', () => {
  sectionCache.put('yt|tube|suscripciones', { x: 1 })
  sectionCache.put('yt|tube|ver-mas-tarde', { x: 2 })
  sectionCache.put('yt|otro|suscripciones', { x: 3 })
  sectionCache.put('otro|tube|suscripciones', { x: 4 })
  invalidateSections('yt', 'tube')
  assert.equal(sectionCache.get('yt|tube|suscripciones'), null)
  assert.equal(sectionCache.get('yt|tube|ver-mas-tarde'), null)
  assert.notEqual(sectionCache.get('yt|otro|suscripciones'), null)
  assert.notEqual(sectionCache.get('otro|tube|suscripciones'), null)
  sectionCache.clear()
})
