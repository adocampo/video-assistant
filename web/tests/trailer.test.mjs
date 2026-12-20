// The hero trailer's pure half: the embed's shape (nocookie, autoplaying,
// jsapi-open so the overlay can mute it), the mute command the overlay posts
// to the iframe, and the four hero modes of the global setting (owner,
// 20-dic). The declarer rule (`ytRefProvider`) died 20-dic with
// the send-to-device trailer: every ficha plays the embed in its own hero.
import test from 'node:test'
import assert from 'node:assert/strict'
import {
  ytEmbed, ytCommand, heroMode, heroPlan, HERO_MODES,
} from '../src/lib/trailer.js'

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

// ── the four hero modes (owner, 20-dic) ──────────────────────────────────────

test('heroMode: the four modes, the old boolean, and junk', () => {
  for (const m of HERO_MODES) assert.equal(heroMode(m), m)
  // the old boolean rides the same key: ON was the muted trailer
  assert.equal(heroMode(true), 'trailer_muted')
  assert.equal(heroMode(false), 'off')
  assert.equal(heroMode(null), 'off')
  assert.equal(heroMode(undefined), 'off')
  assert.equal(heroMode('karaoke'), 'off')
})

test('heroPlan: off never starts, nothing to play never starts', () => {
  const all = { hasTrailer: true, hasTheme: true, activated: true }
  assert.deepEqual(heroPlan('off', all), { play: 'none' })
  assert.deepEqual(heroPlan('trailer_muted', { hasTrailer: false, hasTheme: false, activated: true }),
                   { play: 'none' })
})

test('heroPlan: the muted trailer is plain muted', () => {
  assert.deepEqual(heroPlan('trailer_muted',
    { hasTrailer: true, hasTheme: false, activated: true }),
  { play: 'trailer', muted: true, unmuteInvite: false })
})

test('heroPlan: the sound mode speaks after a click, degrades on F5', () => {
  // a card opened by a click: the browsers allow audio → sound, no invite
  assert.deepEqual(heroPlan('trailer_sound',
    { hasTrailer: true, hasTheme: false, activated: true }),
  { play: 'trailer', muted: false, unmuteInvite: false })
  // a direct load/F5: audio refused → honest muted start WITH the invite
  assert.deepEqual(heroPlan('trailer_sound',
    { hasTrailer: true, hasTheme: false, activated: false }),
  { play: 'trailer', muted: true, unmuteInvite: true })
})

test('heroPlan: the theme wins, and falls back to the MUTED trailer', () => {
  // the tune is what was asked for: it plays over the static backdrop
  assert.deepEqual(heroPlan('theme',
    { hasTrailer: true, hasTheme: true, activated: true }), { play: 'theme' })
  // no trustworthy theme (a movie, almost always): the base the house chose
  // is the muted trailer — never a trailer blasting at full volume
  assert.deepEqual(heroPlan('theme',
    { hasTrailer: true, hasTheme: false, activated: true }),
  { play: 'trailer', muted: true, unmuteInvite: false })
  // neither tune nor trailer: quiet
  assert.deepEqual(heroPlan('theme',
    { hasTrailer: false, hasTheme: false, activated: true }), { play: 'none' })
})
