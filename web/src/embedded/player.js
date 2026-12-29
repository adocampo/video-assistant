// Embedded player page (V4): the /player/demo development page AND the
// /player/r/{launch_id} launch page — one built page, two modes.
// Deliberately tiny — no Vue, no SPA router, no catalog, no global state.
// It owns exactly one Shaka instance and must be able to release it (and
// its listeners) even if the load never finished.
//
// Launch mode (§V4): the page claims the order, fetches the playback
// description (the provider opens exactly one emission there), mounts it,
// and reports frames — «playing»
// only when presented frames grow (rVFC where available, a verifiable
// fallback otherwise). Its telemetry keeps the order honest: heartbeats
// every 10 s, explicit waiting/paused/ended/error, and an explicit stop on
// pagehide — with the server's 40 s expiry as the backstop, because
// pagehide/sendBeacon alone never guarantee delivery.
import shaka from 'shaka-player'
import {
  DEMO, demoConfig, describeError, pageMode, selectDemoSubtitles,
  launchIdOf, flowPaths, createFlowState, beat, frameInfo, grewFrames,
  HEARTBEAT_MS, CONTROL_POLL_MS, reportPosition, applyCommand,
} from './player-core.js'
import { attachSegFilter, relayTokenOf } from '../lib/drm'

const video = document.getElementById('video')
const statusEl = document.getElementById('status')
const errEl = document.getElementById('err')
const tapBtn = document.getElementById('tap')

let player = null
let finished = false

const setStatus = (t) => { statusEl.textContent = t }
const showError = (text) => {
  statusEl.hidden = true
  errEl.hidden = false
  errEl.textContent = text
}
// a live stream's duration is Infinity: only a real number rides a beat
const vidDur = () => (Number.isFinite(video.duration) ? video.duration : 0)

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

// The telemetry of one launch: the flow state (monotonic sequence, no
// timestamps — the server's clock is the only clock) and the page's current
// state, which the heartbeats keep alive.
const flow = createFlowState()
let flowToken = ''
let launchState = 'loading'     // what the page believes its own state is
let hbTimer = null
let ctlTimer = null
let lastCmd = 0                 // last control command id applied (V5)
let lastBeatAt = 0
let emeSent = false
let launchKeySystem = ''        // the key system this launch plays with
let sendBeat = null             // how a beat is delivered (set at /start)

function flowError(e) {
  // the order is gone or terminal: say the reason the server kept, plainly
  const msg = (e && e.message) || 'The launch is no longer active'
  showError(msg)
  stopTimers()
}

function stopTimers() {
  if (hbTimer) { clearInterval(hbTimer); hbTimer = null }
  if (ctlTimer) { clearInterval(ctlTimer); ctlTimer = null }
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
  const info = frameInfo(flow, count, reportPosition(video, player))
  if (!grewFrames(flow.frames, count) && !info.first) return
  const now = Date.now()
  if (info.first || now - lastBeatAt >= 3000) {
    launchState = 'playing'
    send('playing', { position: info.position, duration: vidDur() })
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

// The claim IS the authorization (no approval code), so as soon as the order
// is claimed the page fetches the description and mounts it.
async function mountLaunch(launchId, paths) {
  setStatus('Loading…')
  let desc
  try {
    desc = await jpost(paths.start, { token: flowToken })
  } catch (e) {
    return flowError(e)
  }
  sendBeat = (b) => jpost(paths.events, { token: flowToken, ...b })
  if (desc.navigate) {
    // route A: nothing to mount here — this browser IS the player. The
    // server already marked the order live and knows this handoff; the
    // page's only job is to step aside and let the provider own the
    // screen. From here on the device's own session and Widevine do the
    // work, and the add-on's `showing` sensor keeps the order honest.
    location.replace(String(desc.navigate))
    return
  }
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
    const cfg = {
      streaming: { bufferingGoal: 8, rebufferingGoal: 2, bufferBehind: 6 },
    }
    if (desc.drm && desc.drm.keySystem) {
      // licensors whose output-restricted keys decrypt fine (Prime): relax
      // Shaka's 4012 guard (build patch in vite.config.js)
      window.__vassTolerateOutputRestricted = !!desc.drm.tolerate_restricted
      const drmCfg = { servers: { [desc.drm.keySystem]: desc.drm.license } }
      // Shaka 5 dict-shaped advanced with string-array robustness; no
      // serverCertificate (Chrome refuses Prime's cert, the licensor
      // doesn't need it — see webplayer.js)
      drmCfg.advanced = {
        [desc.drm.keySystem]: {
          videoRobustness: ['SW_SECURE_DECODE'],
          audioRobustness: ['SW_SECURE_CRYPTO'],
        },
      }
      cfg.drm = drmCfg
    }
    // the player's global quality cap: Shaka won't pick a rendition taller
    // than this. The webplayer can't transcode DRM, the ABR ladder is the
    // only lever (desc.max_height comes from the player's quality setting)
    if (desc.max_height)
      cfg.restrictions = { maxHeight: desc.max_height }
    player.configure(cfg)
    await player.load(desc.url)
    startFrameWatch()
    startHeartbeat()
    startControlsPoll()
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
  // deadline pass silently. V5: it carries the CURRENT position too — the
  // session clock is what the bar and the watch state read, and a beat
  // without it used to zero it.
  hbTimer = setInterval(() => {
    if (finished) return
    send(launchState === 'paused' ? 'paused' : launchState,
         { position: reportPosition(video, player), duration: vidDur() })
  }, HEARTBEAT_MS)
}

// V5: the user's remote controls (seek, audio/subs) ride to THIS instance:
// poll the order's queue with the claim token and apply each new command
// with Shaka. A lost poll is silent — the next tick retries, and a command
// that never arrived is simply a control the viewer will repeat.
async function pollControls() {
  if (!flowToken || finished || !player) return
  let r
  try {
    r = await jpost(flowPaths(launchIdOf(location.pathname)).controls,
                    { token: flowToken, since: lastCmd })
  } catch { return }
  for (const c of (r.commands || [])) {
    if (c.id > lastCmd) lastCmd = c.id
    applyCommand(player, c)
  }
}

function startControlsPoll() {
  if (ctlTimer) return
  ctlTimer = setInterval(pollControls, CONTROL_POLL_MS)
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
  // the claim IS the authorization: no code to show, no owner to wait for —
  // fetch the description and mount right away
  mountLaunch(launchId, paths)
}

// --- explicit page events (§V4.5) --------------------------------------------

function wireVideoEvents() {
  video.addEventListener('waiting', () => {
    if (flowToken && !finished) { launchState = 'waiting'; send('waiting') }
  })
  video.addEventListener('pause', () => {
    if (!flowToken || finished || video.ended) return
    launchState = 'paused'
    send('paused', { position: reportPosition(video, player) })
  })
  video.addEventListener('play', () => {
    if (flowToken && !finished) {
      launchState = 'playing'
      send('playing', { position: reportPosition(video, player) })
    }
  })
  video.addEventListener('ended', () => {
    if (!flowToken || finished) return
    finished = true
    setStatus('Finished')
    send('ended', { position: reportPosition(video, player),
                    duration: vidDur() })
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
    return startLaunch(launchId)
  }
  if (mode !== 'demo') return showError('Nothing to play here')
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