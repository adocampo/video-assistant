// The recent-playbacks table: honest states and the stop door. The server
// already asks HA for the live rows; these are the client-side rules — the
// browser row wearing this tab's truth, and who gets a stop button.
import test from 'node:test'
import assert from 'node:assert/strict'
import { histState, canStop, viaLabel } from '../src/lib/history.js'

test('finished rows are honest and stay as the server wrote them', () => {
  for (const s of ['stopped', 'done']) {
    assert.equal(histState({ state: s, stored_state: s, player_id: 3 },
      { browserPlayerId: 3, webActive: true, webPlaying: true }), s)
  }
})

test('a stored «playing» for this tab wears the truth of its own <video>', () => {
  const ctx = { browserPlayerId: 3 }
  const live = { state: 'playing', stored_state: 'playing', player_id: 3 }
  assert.equal(histState(live, { ...ctx, webActive: true, webPlaying: true }), 'playing')
  assert.equal(histState(live, { ...ctx, webActive: true, webPlaying: false }), 'paused')
  // the tab isn't playing: the server's answer stands (desconocido, say)
  assert.equal(histState({ state: 'desconocido', stored_state: 'playing', player_id: 3 },
    { ...ctx, webActive: false }), 'desconocido')
})

test('the overlay never touches another player or another tab', () => {
  // an HA player's row: the web <video> has nothing to say about it
  assert.equal(histState({ state: 'desconocido', stored_state: 'playing', player_id: 7 },
    { browserPlayerId: 3, webActive: true, webPlaying: true }), 'desconocido')
  // no browser player known: nothing to overlay
  assert.equal(histState({ state: 'desconocido', stored_state: 'playing', player_id: 3 },
    {}), 'desconocido')
})

test('stop is offered on rows that are active — or unverifiably so', () => {
  assert.equal(canStop({ stored_state: 'playing' }, 'playing'), true)
  assert.equal(canStop({ stored_state: 'playing' }, 'paused'), true)
  // the server couldn't ask HA, but the row was launched and never stopped:
  // stop is how the user settles a row that may be lying
  assert.equal(canStop({ stored_state: 'playing' }, 'desconocido'), true)
  assert.equal(canStop({ stored_state: 'paused' }, 'desconocido'), true)
  // finished rows never get the button
  assert.equal(canStop({ stored_state: 'stopped' }, 'stopped'), false)
  assert.equal(canStop({ stored_state: 'done' }, 'done'), false)
  assert.equal(canStop({ stored_state: 'stopped' }, 'desconocido'), false)
})

test('via is the recorded source; nothing recorded paints nothing', () => {
  assert.equal(viaLabel({ source: 'RTVE Play' }), 'RTVE Play')
  assert.equal(viaLabel({ source: '' }), '')
  assert.equal(viaLabel({}), '')
})
