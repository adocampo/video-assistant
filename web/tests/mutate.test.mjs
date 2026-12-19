// The pure side of the per-section row actions: which plugins serve the
// mutation endpoint, what the answer means, the exact call the tile makes,
// and which cached section a confirmed change must retire. fetch is stubbed:
// the endpoint mutates a real account, and a test never touches it.
import test from 'node:test'
import assert from 'node:assert/strict'
import { mutationRouters, mutateMessage, canMutate, mutateSectionItem,
         resetMutate, invalidateSection, mutationKind, houseIcon,
         mutationTakesRowOut } from '../src/lib/mutate.js'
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

// --- the house semantics (owner, 19-dic): every removal wears the minus,
// the additions wear the clear glyph the house dictates, and only removals
// take the row out of the grid --------------------------------------------

test('mutationKind: the words of the opaque action decide (removals first)', () => {
  // the owner's four, exactly as the va-yt lane is expected to name them
  assert.equal(mutationKind({ action: 'remove', label: 'Quitar de Ver más tarde' }), 'remove')
  assert.equal(mutationKind({ action: 'unlike', label: 'Quitar «me gusta»' }), 'remove')
  assert.equal(mutationKind({ action: 'remove', label: 'Quitar del Historial' }), 'remove')
  assert.equal(mutationKind({ action: 'remove', label: 'Quitar de Continuar viendo' }), 'remove')
  assert.equal(mutationKind({ action: 'like', label: 'Me gusta' }), 'like')
  assert.equal(mutationKind({ action: 'watchlater', label: 'Añadir a Ver más tarde' }), 'watchlater')
  // the removal reading wins over the later words («quitar de Ver más
  // tarde» is a goodbye, not an addition) and unlike over like
  assert.equal(mutationKind({ action: 'remove', label: 'Quitar de ver más tarde' }), 'remove')
  assert.equal(mutationKind({ action: 'unlike' }), 'remove')
  // other removal words the lanes may use
  for (const a of ['delete', 'clear', 'hide', 'forget', 'borrar', 'ocultar', 'eliminar'])
    assert.equal(mutationKind({ action: a }), 'remove', a)
  // an explicit kind pins it, words be damned
  assert.equal(mutationKind({ action: 'whatever', kind: 'remove' }), 'remove')
  assert.equal(mutationKind({ action: 'remove', kind: 'add' }), 'add')
  // a pinned add can still be NAMED by its words: va-yt 0.14.0's real
  // declarations — kind add, but the house still reads like and watch later
  assert.equal(mutationKind({ action: 'like', kind: 'add', label: 'Me gusta',
                              icon: 'mdi-thumb-up-outline' }), 'like')
  assert.equal(mutationKind({ action: 'watch-later', kind: 'add',
                              label: 'Añadir a Ver más tarde' }), 'watchlater')
  assert.equal(mutationKind({ action: 'unlike', kind: 'remove',
                              label: 'Quitar «me gusta»' }), 'remove')
  assert.equal(mutationKind({ action: 'remove', kind: 'remove',
                              label: 'Quitar de Continuar viendo' }), 'remove')
  // nothing matches: honest unknown
  assert.equal(mutationKind({ action: 'dance' }), 'unknown')
  assert.equal(mutationKind(null), 'unknown')
})

test('houseIcon: minus for every removal, thumb-up for like, clock for watch later', () => {
  // the owner's complaint, pinned: the unlike's thumbs-down is DEAD — the
  // declared icon loses to the house rule for every removal
  assert.equal(houseIcon({ action: 'unlike', label: 'Quitar «me gusta»',
                           icon: 'mdi-thumb-down-outline' }), 'mdi-minus')
  assert.equal(houseIcon({ action: 'remove', label: 'Quitar de Ver más tarde',
                           icon: 'mdi-bookmark-remove-outline' }), 'mdi-minus')
  assert.equal(houseIcon({ action: 'remove', label: 'Quitar del Historial' }), 'mdi-minus')
  // the additions wear the clear glyph the house dictates
  assert.equal(houseIcon({ action: 'like', label: 'Me gusta' }), 'mdi-thumb-up-outline')
  assert.equal(houseIcon({ action: 'watchlater', label: 'Añadir a Ver más tarde' }),
               'mdi-clock-plus-outline')
  assert.equal(houseIcon({ action: 'add_to_wl', label: 'Añadir a Ver más tarde' }),
               'mdi-clock-plus-outline')
  // the plugin's own icon only speaks for what the house doesn't name
  assert.equal(houseIcon({ action: 'dance', icon: 'mdi-dance' }), 'mdi-dance')
  assert.equal(houseIcon({ action: 'dance' }), 'mdi-dots-horizontal')
  // an explicit add without a glyph: a plus, never a guess
  assert.equal(houseIcon({ action: 'whatever', kind: 'add' }), 'mdi-plus')
  assert.equal(houseIcon({ action: 'whatever', kind: 'add', icon: 'mdi-star' }), 'mdi-star')
  // va-yt 0.14.0 live: the pinned adds named by their words still wear the
  // house glyph — the declared bookmark-plus loses to the clock-plus
  assert.equal(houseIcon({ action: 'watch-later', kind: 'add',
                           label: 'Añadir a Ver más tarde',
                           icon: 'mdi-bookmark-plus-outline' }), 'mdi-clock-plus-outline')
  assert.equal(houseIcon({ action: 'like', kind: 'add', label: 'Me gusta' }),
               'mdi-thumb-up-outline')
})

test('mutationTakesRowOut: only removals empty the row — a like leaves the video in place', () => {
  assert.equal(mutationTakesRowOut({ action: 'remove', label: 'Quitar de Ver más tarde' }), true)
  assert.equal(mutationTakesRowOut({ action: 'unlike', label: 'Quitar «me gusta»' }), true)
  assert.equal(mutationTakesRowOut({ action: 'remove', label: 'Quitar del Historial' }), true)
  assert.equal(mutationTakesRowOut({ action: 'like', label: 'Me gusta' }), false)
  assert.equal(mutationTakesRowOut({ action: 'watchlater', label: 'Añadir a Ver más tarde' }), false)
  assert.equal(mutationTakesRowOut({ action: 'dance' }), false)  // unknown: the row stands
  assert.equal(mutationTakesRowOut({ action: 'x', kind: 'remove' }), true)
})
