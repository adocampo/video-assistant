// The person card's two looks, driven without a DOM (the project carries no
// DOM runner): the filmography rides rows or a grid of big posters, the
// choice is remembered per user in the KV prefs, and the marks both looks
// paint with are the server's four state words plus the source badge.
// Run with: npm test (from web/).
import test from 'node:test'
import assert from 'node:assert/strict'
import { VIEWS, normalizeView, STATE, SOURCE } from '../src/lib/personview.js'

test('the card knows exactly two looks', () => {
  assert.deepEqual(VIEWS, ['list', 'grid'])
})

test('whatever the prefs answer, the card always knows how to paint it', () => {
  assert.equal(normalizeView('list'), 'list')
  assert.equal(normalizeView('grid'), 'grid')
  // an unknown or absent look is no reason for a blank page: the rows stand
  assert.equal(normalizeView('mosaic'), 'list')
  assert.equal(normalizeView(undefined), 'list')
  assert.equal(normalizeView(null), 'list')
  assert.equal(normalizeView(''), 'list')
})

test('the four state words wear their colors and icons', () => {
  // the same words the server paints (and the honest green of "it's there")
  assert.deepEqual(Object.keys(STATE), ['have', 'partial', 'waiting', 'canceled'])
  assert.equal(STATE.have.color, '#4caf50')      // green
  assert.equal(STATE.partial.color, '#7c4dff')   // purple
  assert.equal(STATE.waiting.color, '#ff9800')   // orange
  assert.equal(STATE.canceled.color, '#ef5350')  // red
  for (const s of Object.values(STATE)) {
    assert.match(s.icon, /^mdi-/)
  }
  // what can't be computed isn't painted: null (or an unknown word) is no mark
  assert.equal(STATE[null], undefined)
  assert.equal(STATE['maybe'], undefined)
})

test('the source badge only rides the three handles SourceIcon knows', () => {
  assert.deepEqual(SOURCE, { plex: 'plex', vod: 'dispatcharr', local: 'local' })
  assert.equal(SOURCE[null], undefined)
  assert.equal(SOURCE['nobody'], undefined)
})
