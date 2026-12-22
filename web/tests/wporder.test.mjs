import test from 'node:test'
import assert from 'node:assert/strict'
import { wpOrderWebplayer } from '../src/lib/wporder.js'

// The live V4 test caught the gap: the server's now_playing merge speaks
// snake_case (launch_id) while this tab's record speaks camelCase (launchId).
// The approval URL read launchId and posted to /api/webplayer/undefined.
test('the server merge (snake_case launch_id) normalizes to launchId', () => {
  assert.deepEqual(
    wpOrderWebplayer({ launch_id: '57420b2d-7e9f-4a25-b469-e5d44ce140c1',
                       state: 'authorizing' }),
    { launchId: '57420b2d-7e9f-4a25-b469-e5d44ce140c1', state: 'authorizing' })
})

test('this tab\'s record (camelCase launchId) passes through', () => {
  assert.deepEqual(
    wpOrderWebplayer({ launchId: 'abc-123', state: 'playing', playerId: 6 }),
    { launchId: 'abc-123', state: 'playing' })
})

test('no order is null, never a guess', () => {
  assert.equal(wpOrderWebplayer(null), null)
  assert.equal(wpOrderWebplayer(undefined), null)
})
