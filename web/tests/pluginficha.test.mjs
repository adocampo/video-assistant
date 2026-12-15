// The generic plugin ficha: the query a row carries to /plugin-ficha, the
// item the route paints from it, and the live/VOD split the hot swap rides on.
import test from 'node:test'
import assert from 'node:assert/strict'
import { fichaQuery, fichaItem, isLiveTarget } from '../src/lib/pluginficha.js'

test('fichaQuery carries the row fields the card needs', () => {
  const q = fichaQuery({ ref: 'yt:abc', title: 'Un tráiler',
                         poster: 'https://i/x.jpg', duration_ms: 125000,
                         channel: 'Cine Caníbal' })
  assert.deepEqual(q, { ref: 'yt:abc', title: 'Un tráiler',
                        poster: 'https://i/x.jpg', dur: '125',
                        channel: 'Cine Caníbal' })
})

test('fichaQuery: seconds pass as seconds, live rides along, empties stay out', () => {
  assert.deepEqual(fichaQuery({ ref: 'r', title: 'La 1', live: true,
                                duration: 60 }),
                   { ref: 'r', title: 'La 1', dur: '60', live: '1' })
  assert.deepEqual(fichaQuery({ ref: 'r' }), { ref: 'r' })
  // a zero or bogus duration doesn't pollute the query
  assert.equal(fichaQuery({ ref: 'r', duration_ms: 0 }).dur, undefined)
  assert.equal(fichaQuery({ ref: 'r', duration: 'nope' }).dur, undefined)
  // the program name stands in when there is no channel
  assert.equal(fichaQuery({ ref: 'r', program: 'Informe' }).channel, 'Informe')
})

test('fichaItem roundtrips what fichaQuery sent', () => {
  const it = fichaItem(fichaQuery({ ref: 'yt:abc', title: 'T',
                                    poster: 'p', duration_ms: 125000,
                                    channel: 'C', live: true }))
  assert.deepEqual(it, { ref: 'yt:abc', title: 'T', poster: 'p',
                         duration_ms: 125000, channel: 'C', live: true })
})

test('fichaItem on a bare link is just the ref (detail() is all there is)', () => {
  assert.deepEqual(fichaItem({ ref: 'yt:abc' }), { ref: 'yt:abc' })
  assert.deepEqual(fichaItem({}), { ref: '' })
})

test('isLiveTarget: only plugin targets, live flag or a DVR window decide', () => {
  assert.equal(isLiveTarget({ kind: 'plugin', live: 1 }, 0), true)
  assert.equal(isLiveTarget({ kind: 'plugin' }, 7200), true)   // old ctx + DVR
  assert.equal(isLiveTarget({ kind: 'plugin' }, 0), false)     // VOD file
  assert.equal(isLiveTarget({ kind: 'plugin', live: 1 }, 0), true)
  assert.equal(isLiveTarget({ kind: 'plex' }, 600), false)     // VOD semantics
  assert.equal(isLiveTarget(null, 0), false)
})
