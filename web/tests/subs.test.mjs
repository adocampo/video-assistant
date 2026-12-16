// The sidecar decision: a subtitle that rides a VTT url mounts over the
// stream that's already playing (no relaunch, position untouched); anything
// else goes through the relay. And audio NEVER swaps live.
import test from 'node:test'
import assert from 'node:assert/strict'
import { sidecarSwap } from '../src/lib/subs.js'

const tracks = {
  subs: [
    { index: 0, name: 'ES', vtt: '/play/plugin/tok/seg.vtt?u=a' },
    { index: 1, name: 'master-embedded' },        // no vtt: rides the stream
  ],
}

test('choosing a sidecar sub mounts its vtt live', () => {
  assert.equal(sidecarSwap(tracks, '', '0', false, true),
               '/play/plugin/tok/seg.vtt?u=a')
})

test('taking a sidecar off mounts nothing', () => {
  assert.equal(sidecarSwap(tracks, '0', 'none', false, true), '')
  assert.equal(sidecarSwap(tracks, '0', '', false, true), '')
})

test('master renditions and audio changes need the relay', () => {
  assert.equal(sidecarSwap(tracks, '', '1', false, true), null)   // embedded
  assert.equal(sidecarSwap(tracks, '0', '1', false, true), null)  // sidecar→embedded
  assert.equal(sidecarSwap(tracks, '0', '1', true, true), null)   // + audio too
  assert.equal(sidecarSwap(tracks, '', '0', true, true), null)    // audio changed
})

test('not the web player, nothing live', () => {
  assert.equal(sidecarSwap(tracks, '', '0', false, false), null)
})

test('empty shapes never crash', () => {
  assert.equal(sidecarSwap(undefined, '', '0', false, true), null)
  assert.equal(sidecarSwap({ subs: [] }, '', 'none', false, true), null)
  assert.equal(sidecarSwap(tracks, '9', 'none', false, true), null)  // cur not a sidecar
})
