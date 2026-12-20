// The hero trailer's pure half: the embed's shape (nocookie, autoplaying,
// jsapi-open so the overlay can mute it) and the mute command the overlay
// posts to the iframe. The declarer rule (`ytRefProvider`) died 20-dic with
// the send-to-device trailer: every ficha plays the embed in its own hero.
import test from 'node:test'
import assert from 'node:assert/strict'
import { ytEmbed, ytCommand } from '../src/lib/trailer.js'

// the hero player's embed (owner, 20-dic): nocookie, autoplaying from the
// click, fullscreen-capable; enablejsapi opens the door for ytCommand;
// controls=0 kills YouTube's chrome (the center pause the owner vetoed)
test('ytEmbed: the hero player shape', () => {
  assert.equal(ytEmbed('abc123XY'),
    'https://www.youtube-nocookie.com/embed/abc123XY'
    + '?autoplay=1&controls=0&rel=0&modestbranding=1&playsinline=1&enablejsapi=1')
  assert.equal(ytEmbed('a_b-c.d'),
    'https://www.youtube-nocookie.com/embed/a_b-c.d'
    + '?autoplay=1&controls=0&rel=0&modestbranding=1&playsinline=1&enablejsapi=1')
  assert.equal(ytEmbed(''), '')
  assert.equal(ytEmbed(undefined), '')
  assert.equal(ytEmbed(null), '')
})

// the autoplay of the global setting can only start EN MUDO (the browsers'
// policy): the embed carries mute=1 and the overlay unmutes it with a command
test('ytEmbed: the autoplay start is muted', () => {
  assert.ok(ytEmbed('abc123XY', true).endsWith('&enablejsapi=1&mute=1'))
  // the manual play keeps its sound
  assert.ok(!ytEmbed('abc123XY', false).includes('mute=1'))
  assert.ok(!ytEmbed('abc123XY').includes('mute=1'))
})

// the iframe API speaks postMessage of JSON commands (enablejsapi above)
test('ytCommand: the iframe command shape', () => {
  assert.deepEqual(JSON.parse(ytCommand('mute')),
                   { event: 'command', func: 'mute', args: [] })
  assert.deepEqual(JSON.parse(ytCommand('unMute')),
                   { event: 'command', func: 'unMute', args: [] })
  assert.deepEqual(JSON.parse(ytCommand('seekTo', 30, true)),
                   { event: 'command', func: 'seekTo', args: [30, true] })
})
