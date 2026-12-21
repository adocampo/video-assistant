// The hero trailer's pure half: the embed's shape (nocookie, autoplaying,
// jsapi-open so the overlay can mute it), the mute command the overlay posts
// to the iframe, and the hero's autoplay switches of the global settings
// (owner, 21-dic). The declarer rule (`ytRefProvider`) died 20-dic with
// the send-to-device trailer: every ficha plays the embed in its own hero.
import test from 'node:test'
import assert from 'node:assert/strict'
import {
  ytEmbed, ytCommand, heroAuto, heroPlan, HERO_AUTOS,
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

// ── the hero's autoplay switches (owner, 21-dic) ─────────────────────────────

test('heroAuto: the three values and junk', () => {
  for (const a of HERO_AUTOS) assert.equal(heroAuto(a), a)
  assert.equal(heroAuto(null), 'off')
  assert.equal(heroAuto(undefined), 'off')
  assert.equal(heroAuto('karaoke'), 'off')
})

const cfg = (o = {}) => ({ heroAuto: 'off', heroTrailerSound: false,
                           heroThemeSound: false, heroFallback: false, ...o })
const has = (o = {}) => ({ hasTrailer: false, hasTheme: false,
                           activated: true, ...o })

test('heroPlan: off never starts; a missing preferred never starts without fallback', () => {
  assert.deepEqual(heroPlan(cfg(), has({ hasTrailer: true, hasTheme: true })),
                   { play: 'none' })
  // trailer asked for, no trailer, no fallback: fanart (the universal base)
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'trailer' }), has()), { play: 'none' })
  // theme asked for, no theme, no fallback: fanart — NOT the trailer
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'theme' }), has({ hasTrailer: true })),
                   { play: 'none' })
})

test('heroPlan: the trailer speaks after a click, degrades on F5', () => {
  // sound on + a card opened by a click: the browsers allow audio
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'trailer', heroTrailerSound: true }),
                            has({ hasTrailer: true })),
  { play: 'trailer', muted: false, unmuteInvite: false })
  // sound on + direct load/F5: audio refused → muted start WITH the invite
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'trailer', heroTrailerSound: true }),
                            has({ hasTrailer: true, activated: false })),
  { play: 'trailer', muted: true, unmuteInvite: true })
  // sound off: plain muted, no invite (nobody asked for volume)
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'trailer' }), has({ hasTrailer: true })),
  { play: 'trailer', muted: true, unmuteInvite: false })
})

test('heroPlan: the tune follows its own sound switch', () => {
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'theme', heroThemeSound: true }),
                            has({ hasTheme: true })),
  { play: 'theme', muted: false, unmuteInvite: false })
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'theme', heroThemeSound: true }),
                            has({ hasTheme: true, activated: false })),
  { play: 'theme', muted: true, unmuteInvite: true })
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'theme' }), has({ hasTheme: true })),
  { play: 'theme', muted: true, unmuteInvite: false })
})

test('heroPlan: the fallback tries THE OTHER one with its own settings', () => {
  // owner's example: tune ON (with sound), no tune → the trailer with the
  // trailer's switches (here: sound off → muted, no invite)
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'theme', heroThemeSound: true,
                                  heroFallback: true }),
                            has({ hasTrailer: true })),
  { play: 'trailer', muted: true, unmuteInvite: false })
  // and the mirror: trailer ON, no trailer → the tune with ITS OWN switches
  // (the tune's sound is off here: it rolls muted, no invite)
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'trailer', heroFallback: true }),
                            has({ hasTheme: true })),
  { play: 'theme', muted: true, unmuteInvite: false })
  // the tune's own sound ON: the fallback tune speaks
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'trailer', heroFallback: true,
                                  heroThemeSound: true }),
                            has({ hasTheme: true })),
  { play: 'theme', muted: false, unmuteInvite: false })
  // the fallback's sound follows the SOURCE THAT PLAYS, not the preferred
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'theme', heroThemeSound: true,
                                  heroTrailerSound: true, heroFallback: true }),
                            has({ hasTrailer: true })),
  { play: 'trailer', muted: false, unmuteInvite: false })
  // neither there: nothing saves you, fanart
  assert.deepEqual(heroPlan(cfg({ heroAuto: 'theme', heroFallback: true }), has()),
                   { play: 'none' })
})
