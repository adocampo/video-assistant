// Embedded player page (V4): the /player/demo development page AND the
// /player/r/{launch_id} launch page — one built page, two modes.
// Deliberately tiny — no Vue, no SPA router, no catalog, no global state.
// It owns exactly one Shaka instance and must be able to release it (and
// its listeners) even if the load never finished.
//
// Launch mode (§V4): the page claims the order, shows the approval code,
// waits for the owner, fetches the playback description (the provider opens
// exactly one emission there), mounts it, and reports frames — «playing»
// only when presented frames grow (rVFC where available, a verifiable
// fallback otherwise). Its telemetry keeps the order honest: heartbeats
// every 10 s, explicit waiting/paused/ended/error, and an explicit stop on
// pagehide — with the server's 40 s expiry as the backstop, because
// pagehide/sendBeacon alone never guarantee delivery.
import shaka from 'shaka-player'
import {
  DEMO, demoConfig, describeError, pageMode, selectDemoSubtitles,
  launchIdOf, flowPaths, createFlowState, beat, frameInfo, grewFrames,
  HEARTBEAT_MS, APPROVE_POLL_MS,
} from './player-core.js'
import { attachSegFilter, relayTokenOf } from '../lib/drm'

const video = document.getElementById('video')
const titleEl = document.getElementById('title')
const statusEl = document.getElementById('status')
const errEl = document.getElementById('err')
const tapBtn = document.getElementById('tap')
const closeBtn = document.getElementById('close')
const codeEl = document.getElementById('code')
const codeValEl = document.getElementById('codeval')

let player = null
let finished = false

const setStatus = (t) => { statusEl.textContent = t }
const showError = (text) => {
  statusEl.hidden = true
  errEl.hidden = false
  errEl.textContent = text
}

function fail(err) {
  const d = describeError(err)
  if (d.kind === 'gesture') return askForTap()
  showError(d.text)
  destroy()
}

function askForTap() {
  setStatus('')
  tapBtn.hidden = false
}

async function tryPlay() {
  try {
    await video.play()
    setStatus('')
  } catch (e) {
    if (describeError(e).kind === 'gesture') askForTap()
    else fail(e)
  }
}

// Release everything safe to release, any time: before, during or after
// the load. Double destroy must be harmless.
function destroy() {
  tapBtn.hidden = true
  const p = player
  player = null
  if (p) p.destroy().catch(() => {})
}

// --- JSON helpers (the flow API is same-origin: the page's CSP covers it) --

async function jpost(url, body) {
  const r = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  })
  const d = await r.json().catch(() => ({}))
  if (!r.ok) {
    const err = new Error(d.detail || d.error || `HTTP ${r.status}`)
    err.status = r.status
    throw err
  }
  return d
}

async function jget(url) {
  const r = await fetch(url)
  const d = await r.json().catch(() => ({}))
  if (!r.ok) {
    const err = new Error(d.detail || d.error || `HTTP ${r.status}`)
    err.status = r.status
    throw err
  }
  return d
}

// --- launch mode (§V4) -------------------------------------------------------

function showCode(code) {
  codeValEl.textContent = code
  codeEl.hidden = false
  setStatus('Waiting for approval…')
}

function hideCode() { codeEl.hidden = true }

// The telemetry of one launch: the flow state (monotonic sequence, no
// timestamps — the server's clock is the only clock) and the page's current
// state, which the heartbeats keep alive.
const flow = createFlowState()
let flowToken = ''
let launchState = 'loading'     // what the page believes its own state is
let hbTimer = null
let pollTimer = null
let lastBeatAt = 0
let emeSent = false
let launchKeySystem = ''        // the key system this launch plays with
let sendBeat = null             // how a beat is delivered (set at /start)

function flowError(e) {
  // the order is gone or terminal: say the reason the server kept, plainly
  const msg = (e && e.message) || 'The launch is no longer active'
  hideCode()
  showError(msg)
  stopTimers()
}

function stopTimers() {
  if (hbTimer) { clearInterval(hbTimer); hbTimer = null }
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

// One telemetry beat. Failures are silent on purpose: a lost beat must not
// kill the playback — the 40 s expiry is the backstop that retires a page
// whose reports stopped arriving (§V4.5).
async function send(state, extra = {}) {
  if (!flowToken || !sendBeat) return
  lastBeatAt = Date.now()
  try {
    await sendBeat(beat(flow, state, extra))
  } catch { /* lost beat: the deadline backstop owns the truth */ }
}

// The frame criterion (§V4.5, shared with W): presented frames GREW →
// «playing». rVFC counts presented frames exactly; the fallback reads the
// video's clock between timeupdate ticks — coarser, but verifiable. A frame
// count that did not grow is not a frame: no beat.
function onFrames(count) {
  const info = frameInfo(flow, count, video.currentTime || 0)
  if (!grewFrames(flow.frames, count) && !info.first) return
  const now = Date.now()
  if (info.first || now - lastBeatAt >= 3000) {
    launchState = 'playing'
    send('playing', { position: info.position, duration: video.duration || 0 })
    if (info.first) sealEmeProof()
  }
}

function startFrameWatch() {
  if (typeof video.requestVideoFrameCallback === 'function') {
    let n = 0
    const cb = () => {
      n += 1
      onFrames(n)
      video.requestVideoFrameCallback(cb)
    }
    video.requestVideoFrameCallback(cb)
  } else {
    // verifiable fallback: the clock moving is pixels moving
    let last = -1
    video.addEventListener('timeupdate', () => {
      const t = video.currentTime || 0
      if (t > last) { last = t; onFrames(t) }
    })
  }
}

// V3's signal 3 from a REAL launch (§V4): protected content PRESENTED
// FRAMES on this very Echo with this key system — the CDM could not have
// decrypted without working, so the frames ARE the proof. Once per launch,
// and only with the key system the launch actually plays with (never a
// guess, never a probe): sealing happens on the first frame, after mount.
function sealEmeProof() {
  if (emeSent || !flowToken || !launchKeySystem) return
  emeSent = true
  jpost(flowPaths(launchIdOf(location.pathname)).eme,
        { token: flowToken, key_systems: [launchKeySystem] })
        .catch(() => {})
}

// Wait for the owner's approval: poll the order's public state (it carries no
// content data — no title, no reference) until it is approved (loading) or
// terminal. Network loss keeps polling: the order's own deadlines are the
// backstop, and a late approval still finds the page waiting.
function waitApproval(launchId) {
  const paths = flowPaths(launchId)
  pollTimer = setInterval(async () => {
    let s
    try { s = await jget(paths.state) } catch { return }
    if (s.state === 'loading') {
      clearInterval(pollTimer); pollTimer = null
      hideCode()
      mountLaunch(launchId, paths)
    } else if (s.state === 'error' || s.state === 'stopped') {
      flowError(new Error(s.error || 'The launch is no longer active'))
    }
  }, APPROVE_POLL_MS)
}

async function mountLaunch(launchId, paths) {
  setStatus('Loading…')
  let desc
  try {
    desc = await jpost(paths.start, { token: flowToken })
  } catch (e) {
    return flowError(e)
  }
  sendBeat = (b) => jpost(paths.events, { token: flowToken, ...b })
  if (desc.title) titleEl.textContent = desc.title
  if (desc.drm && desc.drm.keySystem) launchKeySystem = String(desc.drm.keySystem)
  try {
    if (!shaka.Player.isBrowserSupported())
      return flowError(new Error('This browser cannot play protected video'))
    shaka.polyfill.installAll()
    player = new shaka.Player()
    await player.attach(video)
    // the relayed manifest carries the origin's BaseURL: expanded segments
    // are origin-absolute URIs and this filter sends them back through the
    // seg relay (the SPA does the same in webplayer.js's createShaka — the
    // embedded page had no filter at all, and the browser hit the DRM CDN
    // directly, cross-origin and header-less: the silent stall of the live
    // V4 test). The token rides the manifest URL itself.
    attachSegFilter(player, shaka, relayTokenOf(desc.url))
    if (desc.drm && desc.drm.keySystem) {
      player.configure({
        drm: { servers: { [desc.drm.keySystem]: desc.drm.license } },
        streaming: { bufferingGoal: 8, rebufferingGoal: 2, bufferBehind: 6 },
      })
    }
    await player.load(desc.url)
    startFrameWatch()
    startHeartbeat()
    await tryPlay()
  } catch (e) {
    if (player === null) return   // already torn down by close
    // the page died: tell the order explicitly (a code, never free text)
    send('error', { error: describeError(e).kind })
    fail(e)
  }
}

function startHeartbeat() {
  // §5: a report every 10 s even while paused — the liveness signal. The
  // frame beats above cover the playing case; this one never lets the
  // deadline pass silently.
  hbTimer = setInterval(() => {
    if (finished) return
    send(launchState === 'paused' ? 'paused' : launchState)
  }, HEARTBEAT_MS)
}

async function startLaunch(launchId) {
  const paths = flowPaths(launchId)
  setStatus('Opening…')
  let claim
  try {
    claim = await jpost(paths.claim, {})
  } catch (e) {
    return flowError(e)
  }
  flowToken = claim.token
  if (claim.code) showCode(claim.code)
  waitApproval(launchId)
}

// --- explicit page events (§V4.5) --------------------------------------------

function wireVideoEvents() {
  video.addEventListener('waiting', () => {
    if (flowToken && !finished) { launchState = 'waiting'; send('waiting') }
  })
  video.addEventListener('pause', () => {
    if (!flowToken || finished || video.ended) return
    launchState = 'paused'
    send('paused', { position: Math.round(video.currentTime || 0) })
  })
  video.addEventListener('play', () => {
    if (flowToken && !finished) {
      launchState = 'playing'
      send('playing', { position: Math.round(video.currentTime || 0) })
    }
  })
  video.addEventListener('ended', () => {
    if (!flowToken || finished) return
    finished = true
    setStatus('Finished')
    send('ended', { position: Math.round(video.currentTime || 0),
                    duration: video.duration || 0 })
    stopTimers()
  })
  video.addEventListener('error', () => {
    if (finished || !flowToken) return
    send('error', { error: 'video' })
    stopTimers()
  })
}

// --- demo mode (V1, unchanged) -----------------------------------------------

async function start() {
  const mode = pageMode(location.pathname)
  if (mode === 'launch') {
    const launchId = launchIdOf(location.pathname)
    if (!launchId) return showError('Nothing to play here')
    wireVideoEvents()
    closeBtn.addEventListener('click', closeLaunch)
    return startLaunch(launchId)
  }
  if (mode !== 'demo') return showError('Nothing to play here')
  titleEl.textContent = DEMO.title
  try {
    if (!shaka.Player.isBrowserSupported())
      return showError('This browser cannot play protected video')
    shaka.polyfill.installAll()
    player = new shaka.Player()
    await player.attach(video)
    player.configure(demoConfig(window.innerWidth))
    await player.load(DEMO.mpd)
    selectDemoSubtitles(player)
    await tryPlay()
  } catch (e) {
    if (player === null) return // already torn down by close
    fail(e)
  }
}

// The close button on a launch: an explicit stop of the order (best effort —
// the server's expiry is the backstop), then the window goes away.
async function closeLaunch() {
  destroy()
  finished = true
  stopTimers()
  if (flowToken) {
    try {
      await jpost(flowPaths(launchIdOf(location.pathname)).end,
                  { token: flowToken })
    } catch { /* the expiry backstop owns the truth */ }
  }
  window.close() // only honored when the renderer opened this window
  // still here: the page is inert, say so instead of pretending
  setStatus('Closed — you can leave this page')
}

tapBtn.addEventListener('click', async () => {
  tapBtn.hidden = true
  await tryPlay()
})

video.addEventListener('ended', () => {
  if (pageMode(location.pathname) === 'launch') return  // wireVideoEvents owns it
  finished = true
  setStatus('Finished')
})

video.addEventListener('error', () => {
  if (pageMode(location.pathname) === 'launch') return  // fail()/beats own it
  if (!finished) showError('The video stopped unexpectedly')
})

closeBtn.addEventListener('click', () => {
  if (pageMode(location.pathname) === 'launch') return  // closeLaunch wired in start()
  destroy()
  window.close() // only honored when the renderer opened this window
  // still here: the page is inert, say so instead of pretending
  finished = true
  setStatus('Closed — you can leave this page')
})

// the renderer may tear the page down at any moment: give Shaka the chance,
// and ask the order to close explicitly — pagehide alone never guarantees
// delivery, so the server's 40 s report expiry is the backstop (§V4.5).
window.addEventListener('pagehide', () => {
  destroy()
  if (flowToken && !finished) {
    finished = true
    try {
      navigator.sendBeacon(
        flowPaths(launchIdOf(location.pathname)).end,
        new Blob([JSON.stringify({ token: flowToken })],
                 { type: 'application/json' }))
    } catch { /* best effort, as always */ }
  }
})

start()