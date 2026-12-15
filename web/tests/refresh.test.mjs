// The home's background refresh: coming back to the tab must reload it (the
// owner's «Continue watching» only moved with a hard refresh), a hidden tab
// must not ask, and the gentle poll must keep the open tab honest. Plain
// node:test with a fake document/window — the project carries no DOM runner,
// and `load` here is the fetch stand-in: counting its calls is counting the
// refetches. Run with: npm test (from web/).
import test from 'node:test'
import assert from 'node:assert/strict'
import { attachAutoRefresh } from '../src/lib/refresh.js'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

function fakeEnv() {
  const doc = new EventTarget()
  doc.hidden = false
  return { doc, win: new EventTarget() }
}

test('focus reloads the home', async () => {
  const { doc, win } = fakeEnv()
  let loads = 0
  const detach = attachAutoRefresh(() => loads++,
                                   { doc, win, everyMs: 10_000, coalesceMs: 5 })
  win.dispatchEvent(new Event('focus'))
  await sleep(40)
  assert.equal(loads, 1)
  detach()
})

test('a hidden tab never asks; coming back does', async () => {
  const { doc, win } = fakeEnv()
  let loads = 0
  const detach = attachAutoRefresh(() => loads++,
                                   { doc, win, everyMs: 10_000, coalesceMs: 5 })
  doc.hidden = true
  win.dispatchEvent(new Event('focus'))
  doc.dispatchEvent(new Event('visibilitychange'))
  await sleep(40)
  assert.equal(loads, 0)                       // nobody is watching: no reload
  doc.hidden = false
  doc.dispatchEvent(new Event('visibilitychange'))
  await sleep(40)
  assert.equal(loads, 1)                       // back: the rows refresh
  detach()
})

test('focus and visibility arriving together reload once', async () => {
  // alt-tab fires both events: one burst, one reload
  const { doc, win } = fakeEnv()
  let loads = 0
  const detach = attachAutoRefresh(() => loads++,
                                   { doc, win, everyMs: 10_000, coalesceMs: 5 })
  win.dispatchEvent(new Event('focus'))
  doc.dispatchEvent(new Event('visibilitychange'))
  await sleep(40)
  assert.equal(loads, 1)
  detach()
})

test('the gentle poll reloads while the tab is visible', async () => {
  const { doc, win } = fakeEnv()
  let loads = 0
  const detach = attachAutoRefresh(() => loads++, { doc, win, everyMs: 15, coalesceMs: 1 })
  await sleep(60)
  assert.ok(loads >= 2, `expected a couple of polls, got ${loads}`)
  doc.hidden = true
  const seen = loads
  await sleep(50)
  assert.equal(loads, seen)                    // hidden: the poll goes quiet
  detach()
})

test('detach stops everything', async () => {
  const { doc, win } = fakeEnv()
  let loads = 0
  const detach = attachAutoRefresh(() => loads++, { doc, win, everyMs: 15, coalesceMs: 1 })
  detach()
  win.dispatchEvent(new Event('focus'))
  await sleep(50)
  assert.equal(loads, 0)
})
