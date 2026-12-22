// Pure logic of the embedded player page: what to play, how to configure
// Shaka, and what the user should read when it fails. No DOM and no Shaka
// import here on purpose: node can test it (web/tests/embedded.test.mjs).

// The public Widevine sample and the authorized configuration, identical
// to techo5-webplayer's renderer demo (cmd/renderer/demo.html): Sintel
// over Google's demo licensor, H.264 + AAC, a height cap by viewport and
// small buffers for weak devices. Development only — never a commercial
// provider's content.
export const DEMO = {
  title: 'Widevine demo',
  mpd: 'https://storage.googleapis.com/shaka-demo-assets/angel-one-widevine/dash.mpd',
  license: 'https://proxy.uat.widevine.com/proxy',
  keySystem: 'com.widevine.alpha',
}

// The Show 5 screen is 960x480: at that width (or less) the demo caps to
// 360p, elsewhere 480p. Same rule the renderer demo applies.
export function demoConfig(width) {
  const height = width <= 960 ? 360 : 480
  return {
    drm: { servers: { [DEMO.keySystem]: DEMO.license } },
    preferredVideoCodecs: ['avc1'],
    preferredAudioCodecs: ['mp4a'],
    restrictions: { minHeight: height, maxHeight: height },
    streaming: { bufferingGoal: 8, rebufferingGoal: 2, bufferBehind: 6 },
  }
}

// Map a failure to what the page shows. `kind` drives the behavior
// (gesture asks for a tap, the rest are honest dead ends); the text is
// for the user, in the page's language (development page: English).
export function describeError(err) {
  const name = (err && err.name) || ''
  if (name === 'NotAllowedError' || name === 'NotSupportedError')
    return { kind: 'gesture', text: 'Autoplay blocked — tap to play' }
  const code = err && err.code
  if (code === 6001 || code === 6002)
    return { kind: 'cdm', text: 'No Widevine CDM in this browser' }
  if (code === 6003 || code === 6007)
    return { kind: 'license', text: `The license was refused (code ${code})` }
  if (code === 4008 || code === 4009)
    return { kind: 'license', text: `The license request failed (code ${code})` }
  if (code === 1000 || code === 1001 || code === 1002)
    return { kind: 'network', text: 'Cannot reach the manifest or the license' }
  if (code === 3001 || code === 3002)
    return { kind: 'network', text: 'The manifest could not be fetched' }
  return { kind: 'fatal',
           text: `Playback failed${code ? ` (code ${code})` : ''}` }
}

// The demo asset carries WebVTT subtitles (en, el, fr, pt-BR): pick the
// English ones right after load, exactly like the renderer demo does (W
// commit c5962ef). Shaka 5 has no text-visibility API: a selected text
// track is the rendered one, and selectTextTrack is a no-op when the
// content has no such track — pages without subtitles are unaffected.
export function selectDemoSubtitles(player) {
  const tracks = player.getTextTracks() || []
  const en = tracks.find((t) => (t.language || '').startsWith('en'))
  if (en) player.selectTextTrack(en)
}

// Where the page plays: /player/demo is the development page; /player/r/{id}
// is the launch page (V4): it claims the order, shows the approval code and
// plays once the owner approves. Anything else is not ours to play.
export function pageMode(pathname) {
  if (pathname === '/player/demo') return 'demo'
  if (/^\/player\/r\/[^/]+$/.test(pathname)) return 'launch'
  return 'unknown'
}

// The launch id from the pathname (the page's only credential is the claim
// token it gets from /claim — the id itself identifies, it never grants).
export function launchIdOf(pathname) {
  const m = /^\/player\/r\/([^/]+)$/.exec(pathname)
  return m ? m[1] : ''
}

// The flow API paths of one order (§V4): claim, state, start, events, end,
// eme — all same-origin, so the page's CSP (connect-src 'self') covers them.
export function flowPaths(launchId) {
  const base = `/api/webplayer/${launchId}`
  return {
    claim: `${base}/claim`,
    state: `${base}/state`,
    start: `${base}/start`,
    events: `${base}/events`,
    end: `${base}/end`,
    eme: `${base}/eme`,
  }
}

// --- the telemetry state machine (§V4.5) -------------------------------------
// The page's side of the contract: a monotonic sequence (the server refuses
// stale ones — a late beat can never rewrite history) and NO timestamps at
// all: the server's clock is the only clock that counts, so a page with a
// fast clock cannot stretch a deadline.

export function createFlowState() {
  return { seq: 0, frames: -1, firstFrame: false, sent: false }
}

// One beat to send. `state` is one of playing/paused/waiting/ended/error.
export function beat(st, state, extra = {}) {
  st.seq += 1
  return { seq: st.seq, state, ...extra }
}

// §V4.5 frame criterion, shared with lane W: the page reports «playing»
// when the number of frames PRESENTED on the visible video GREW. rVFC gives
// the exact presented-frame count; the fallback (the video's currentTime
// advancing between timeupdate ticks) is coarser but verifiable — both mean
// the same honest thing: pixels are moving. A count that did not grow is
// not a frame: no beat.
export function grewFrames(prev, cur) {
  return Number.isFinite(Number(cur)) && Number(cur) > Number(prev)
}

// The frame bookkeeping of a beat: whether this frame count GREW (the
// criterion), whether it is the FIRST frame (the one that opens the single
// PlaybackSession on the server), and the position the beat carries (the
// video's own clock in seconds — the frame count decides liveness, never
// position).
export function frameInfo(st, count, position = 0) {
  const grew = grewFrames(st.frames, count)
  const first = grew && !st.firstFrame
  if (grew) {
    st.frames = Number(count)
    st.firstFrame = true
  }
  return { position: Math.max(0, Math.round(Number(position) || 0)), first }
}

// Heartbeat period (§5): report every 10 s even while paused — the liveness
// signal that keeps the order honest. 40 s without reports = expired.
export const HEARTBEAT_MS = 10000

// Poll period of the approval wait (§5: 120 s to approve — the page checks
// often enough to notice the owner quickly, politely enough to not hammer).
export const APPROVE_POLL_MS = 2000
