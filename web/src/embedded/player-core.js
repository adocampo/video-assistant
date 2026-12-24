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
// is the launch page (V4): it claims the order and plays right away (there is
// no approval code). Anything else is not ours to play.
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
// V5 adds `controls`: the poll that picks up the seek/track commands the
// user queued on the order (the add-on's door only knows the transport verbs).
export function flowPaths(launchId) {
  const base = `/api/webplayer/${launchId}`
  return {
    claim: `${base}/claim`,
    state: `${base}/state`,
    start: `${base}/start`,
    events: `${base}/events`,
    end: `${base}/end`,
    eme: `${base}/eme`,
    controls: `${base}/controls`,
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

// --- remote controls on this instance (V5) ------------------------------------
// The user queues commands on the order (seek, audio/subs by index or
// language); the page picks them up with its claim token and applies them
// with Shaka on THIS instance — no relaunch, no second seat. The command
// shape is the backend's, verbatim (tests/test_webplayer_flow.py pins it):
//   {"id": N, "kind": "seek", "position": P}
//   {"id": N, "kind": "audio", "track": "es" | "0"}
//   {"id": N, "kind": "subs",  "track": "en" | "1" | "none"}
// The poll is faster than the heartbeat: a seek from the bar should land in
// about a second, not in ten.
export const CONTROL_POLL_MS = 2000

// The seekable window Shaka reports. Shaka 5 exposes `seekRange()` as a
// method; older builds used a property. Either shape is read here so the
// page never invents a window that isn't there.
function rangeOf(player) {
  try {
    const r = player && player.seekRange
    return typeof r === 'function' ? r.call(player) : r
  } catch { return null }
}

// The position a beat carries, in seconds. VOD: the video's own clock. Live
// (DVR): seconds INSIDE the window — Shaka's playhead rides the presentation
// timeline, so the raw currentTime of a live stream is a meaningless big
// number; the window-relative one is what the bar and the watch state mean.
export function reportPosition(video, player) {
  const t = Math.max(0, Number(video && video.currentTime) || 0)
  const live = !!(player && typeof player.isLive === 'function' && player.isLive())
  const r = live && rangeOf(player)
  if (r && Number.isFinite(r.start) && t >= r.start) return Math.round(t - r.start)
  return Math.round(t)
}

// Where a seek lands in Shaka's timeline. The command carries seconds: from
// the item's start on VOD, from the start of the DVR window on live. The
// window Shaka actually sees is the final cap — on live you cannot go back
// further than what the stream keeps, nor past the live edge.
export function seekTarget(player, position) {
  const p = Math.max(0, Math.round(Number(position) || 0))
  const r = rangeOf(player)
  if (!r || !Number.isFinite(r.start) || !Number.isFinite(r.end) || r.end <= r.start)
    return p                                   // no window known: trust the request
  const live = typeof player.isLive === 'function' && player.isLive()
  const t = live ? r.start + p : p
  return Math.min(Math.max(t, r.start), r.end)
}

// The track a command asks for, from Shaka's live list: an index in the
// announced order («0», «1»…) or a language prefix («es» matches «es-419»).
// Nothing matched → null: a track the stream doesn't carry is never invented.
export function pickTrack(list, want) {
  const ls = Array.isArray(list) ? list.filter(Boolean) : []
  const w = String(want ?? '').trim().toLowerCase()
  if (!w) return null
  if (/^\d+$/.test(w)) return ls[Number(w)] ?? null
  return ls.find((t) => String(t.language || '').toLowerCase().startsWith(w)) || null
}

// Force a selection the way the relay forces DEFAULT= on an HLS master:
// Shaka 5's explicit track selection — `selectAudioTrack`/`selectTextTrack`
// take the track OBJECT from the live list (not an id), and auto-adaptation
// never overrides it. «none» on subs is the explicit off switch: Shaka
// unloads the text track with `selectTextTrack(null)`.
export function applyTrack(player, kind, want) {
  if (kind === 'subs' && String(want).toLowerCase() === 'none') {
    player.selectTextTrack(null)
    return true
  }
  const list = kind === 'audio' ? player.getAudioTracks() : player.getTextTracks()
  const t = pickTrack(list, want)
  if (!t) return false
  if (kind === 'audio') player.selectAudioTrack(t)
  else player.selectTextTrack(t)
  return true
}

// Apply one control command. Returns the kind applied ('' when the command
// asked for something this instance cannot do — an honest no-op, never a
// guess). A seek that Shaka rejects (outside the seekable window) is swallowed.
export function applyCommand(player, cmd) {
  if (!player || !cmd) return ''
  try {
    if (cmd.kind === 'seek') {
      player.seek(seekTarget(player, cmd.position))
      return 'seek'
    }
    if (cmd.kind === 'audio' || cmd.kind === 'subs')
      return applyTrack(player, cmd.kind, cmd.track) ? cmd.kind : ''
  } catch { /* a dead player answers no commands */ }
  return ''
}
