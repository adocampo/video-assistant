// Integrated web player (the "Web" entry in the player list, MA-style).
// Reactive state + a <video> element mounted by PlayerBar. TS from the proxy
// and Dispatcharr goes through mpegts.js (MSE, direct mode); plugin HLS goes
// through hls.js; everything else uses the native <video>.
import { reactive } from 'vue'
import mpegts from 'mpegts.js'
import Hls from 'hls.js'
import { api } from './api'
import { relayTokenOf, routeToRelay } from './drm'

// Spec-strict browsers (Firefox) refuse decodingInfo() when the config carries
// a keySystemConfiguration on an insecure origin — while EME itself works fine
// over http. Shaka pre-screens every variant through decodingInfo and, with no
// fallback, reads the refusal as "nothing here is playable" (error 6001, the
// DRM chip). Chrome never refuses, so we only answer the question ourselves
// when the browser actually throws: codec support via MSE, DRM via a real EME
// probe. Honest verdict, no behavior change where decodingInfo works.
if (navigator.mediaCapabilities?.decodingInfo) {
  const mc = navigator.mediaCapabilities
  const orig = mc.decodingInfo.bind(mc)
  mc.decodingInfo = (config) => {
    const k = config?.keySystemConfiguration
    if (!k) return orig(config)
    return orig(config).catch((e) => {
      if (e?.name !== 'SecurityError' || window.isSecureContext) throw e
      const dec = (c) => !!c?.contentType && MediaSource.isTypeSupported(c.contentType)
      const caps = [...(k.audioCapabilities || []), ...(k.videoCapabilities || [])]
      return navigator.requestMediaKeySystemAccess(k.keySystem, [{
        initDataTypes: k.initDataTypes,
        audioCapabilities: k.audioCapabilities || [],
        videoCapabilities: k.videoCapabilities || [],
      }]).then(
        (access) => ({
          supported: caps.every(dec),
          keySystemAccess: caps.every(dec) ? access : null,
          audio: { decodable: true, smooth: true, powerEfficient: false },
          video: { decodable: true, smooth: true, powerEfficient: false },
        }),
        () => ({ supported: false, keySystemAccess: null,
                 audio: { decodable: false }, video: { decodable: false } }))
    })
  }
}

export const webPlayer = reactive({
  active: false,       // something is loaded (the bar is shown)
  playing: false,
  title: '',
  via: '',             // direct | proxy | file | darr
  url: '',
  seekable: false,     // false for live (TS without duration)
  duration: 0,         // seconds
  currentTime: 0,
  volume: Number(localStorage.getItem('vass-webvolume') ?? 0.8),
  muted: false,
  error: '',
  drm: false,          // Shaka is driving (Widevine): the bar wears the chip
  tracks: null,        // DRM: { audio: [...], subs: [...] } from Shaka itself
})

// Console handle: the player's live state readable from devtools (and from
// the test harness) without the Vue devtools extension.
if (typeof window !== 'undefined') window.__webPlayer = webPlayer

let video = null
let tsPlayer = null    // mpegts.js instance when we are in TS mode
let hlsPlayer = null   // hls.js instance when the stream is M3U8 (plugins)
let shakaPlayer = null // shaka instance when the stream is DRM (DASH+Widevine)
let cacheTimer = null  // background remux polling
let startAt = 0        // seconds of footage where the live stream starts
let liveStream = false // live stream (proxy or normalized file): seek = relaunch
let pendingSeek = 0    // resumed start on a native file: applied on metadata
let fromStart = false  // the relay already cut the HLS: play from its first segment

// mpegts calls media.play() without catching: if a seek/stop arrives before it
// resolves, the browser throws AbortError ("play interrupted by pause"). It is
// benign (the next playback wins), so we swallow it here globally.
if (typeof window !== 'undefined') {
  window.addEventListener('unhandledrejection', (e) => {
    if (e.reason?.name === 'AbortError') e.preventDefault()
  })
}

export function attachVideo(el) {
  video = el
  if (!video) return
  video.volume = webPlayer.volume
  video.muted = webPlayer.muted
  const evDbg = (e) => { if (webPlayer.via === 'darr') dbg(`vid:${e?.type ?? '?'}`, bufState()) }
  for (const ev of ['waiting', 'stalled', 'playing', 'canplay', 'canplaythrough', 'suspend'])
    video.addEventListener(ev, evDbg)
  const sync = () => {
    // on live streams (proxy, normalized file) the element always starts at
    // ~0: the real position is startAt + t
    const t = video.currentTime || 0
    webPlayer.currentTime = liveStream ? startAt + t : t
    const d = Number.isFinite(video.duration) ? video.duration : 0
    if (d > 0) {
      webPlayer.duration = d
      webPlayer.seekable = true
    }
    // no element duration (live/remux): keep the metadata one
  }
  video.addEventListener('timeupdate', sync)
  video.addEventListener('durationchange', sync)
  video.addEventListener('loadedmetadata', () => {
    sync()
    if (pendingSeek) {
      try { video.currentTime = pendingSeek } catch { /* no duration yet */ }
      pendingSeek = 0
    }
  })
  video.addEventListener('ended', () => { webPlayer.playing = false })
  video.addEventListener('pause', () => { webPlayer.playing = false })
  video.addEventListener('play', () => { webPlayer.playing = true })
  video.addEventListener('error', () => { webPlayer.error = 'video' })
}

function destroyTs() {
  stopStallWatch()
  if (!tsPlayer) return
  try { tsPlayer.pause(); tsPlayer.unload(); tsPlayer.detachMediaElement(); tsPlayer.destroy() } catch { /* already dead */ }
  tsPlayer = null
}

function destroyHls() {
  if (!hlsPlayer) return
  try { hlsPlayer.destroy() } catch { /* already dead */ }
  hlsPlayer = null
}

function destroyShaka() {
  webPlayer.tracks = null
  drmPref = null
  if (!shakaPlayer) return
  const p = shakaPlayer
  shakaPlayer = null
  try { p.destroy().catch(() => { /* already dead */ }) } catch { /* already dead */ }
}

// The relay's MPD carries its own audio and subtitle tracks (Netflix ships a
// handful of each), and Shaka switches them hot — no relaunch, unlike the
// Kodi-side track menu. The bar reads webPlayer.tracks and calls setDrmTrack.
// Shaka v5 merges audio+video into single 'variant' tracks, so audio comes
// from getAudioTracks() — whose entries carry no stable id on DASH, hence
// the raw objects are kept and handed back to selectAudioTrack.
let drmAudio = []
let drmText = []

// Preselection from the ficha: the language the card chose (the provider's
// own default, or this item's last pick) rides on the drm announcement and
// is applied once Shaka's track lists exist — audio arrives on
// 'trackschanged', text on 'texttrackschanged', so each half of the wish
// is consumed the moment its list answers. Tags match on their base: the
// ficha says «es», the MPD says «es-ES».
let drmPref = null   // { audio: 'es', subs: 'es-ES' | 'none' }

function langMatch(have, want) {
  if (!have || !want) return false
  return String(have).toLowerCase().split('-')[0]
    === String(want).toLowerCase().split('-')[0]
}

function applyDrmPref() {
  if (!drmPref || !shakaPlayer) return
  try {
    if (drmPref.audio) {
      const t = drmAudio.find((x) => langMatch(x.language, drmPref.audio))
      if (t) {
        if (!t.active) shakaPlayer.selectAudioTrack(t)
        drmPref.audio = ''
      }
    }
    if (drmPref.subs) {
      if (drmPref.subs === 'none') {
        if (drmText.some((x) => x.active)) shakaPlayer.selectTextTrack(null)
        drmPref.subs = ''
      } else {
        const t = drmText.find((x) => langMatch(x.language, drmPref.subs))
        if (t) {
          if (!t.active) shakaPlayer.selectTextTrack(t)
          drmPref.subs = ''
        }
      }
    }
  } catch (e) {
    console.error('[vass] shaka preselect failed', e)
    drmPref = null
  }
  if (drmPref && !drmPref.audio && !drmPref.subs) drmPref = null
}

function refreshDrmTracks() {
  if (!shakaPlayer) {
    webPlayer.tracks = null; drmAudio = []; drmText = []; return
  }
  try {
    drmAudio = shakaPlayer.getAudioTracks()
    const audio = drmAudio.map((t, i) => ({ index: i, lang: t.language || '',
                                            name: t.label || '',
                                            active: !!t.active }))
    drmText = shakaPlayer.getTextTracks()
    const subs = drmText.map((t, i) => ({ index: i, lang: t.language || '',
                                          name: t.label || '',
                                          active: !!t.active }))
    webPlayer.tracks = audio.length || subs.length ? { audio, subs } : null
  } catch { webPlayer.tracks = null }
  applyDrmPref()
}

export function setDrmTrack(kind, value) {
  if (!shakaPlayer || value === '' || value == null) return
  try {
    if (kind === 'audio') {
      const t = drmAudio[Number(value)]
      if (t && !t.active) shakaPlayer.selectAudioTrack(t)
    } else if (kind === 'subs') {
      // v5: selectTextTrack takes the track object; null turns text off
      if (value === 'none') shakaPlayer.selectTextTrack(null)
      else {
        const t = drmText[Number(value)]
        if (t) shakaPlayer.selectTextTrack(t)
      }
    }
  } catch (e) {
    console.error('[vass] shaka track switch failed', e)
  }
  refreshDrmTracks()
}

// DRM (Widevine) through Shaka: the manifest is our relay's (the core served
// it with the origin's BaseURL injected) and the request filter routes every
// other request — manifests refreshes and expanded segments alike — through
// the seg relay. The license already points at our license relay (servers
// below): the plugin's headers (x-tcdn-token, nv-authorizations) are added
// there, server-side, so the browser never sees the DRM tokens and never
// talks cross-origin. Shaka is imported dynamically: only DRM streams pay
// its weight, the rest of the plugins never touch it.
async function createShaka(url, drm) {
  webPlayer.drm = true
  // Prime's keys come back output-restricted yet Chrome's L3 CDM decrypts
  // them anyway: relax Shaka's 4012 guard for licensors that declare it
  // (build patch in vite.config.js reads this per key-status check)
  window.__vassTolerateOutputRestricted = !!drm.tolerate
  drmPref = drm.prefAudio || drm.prefSubs
    ? { audio: String(drm.prefAudio || ''), subs: String(drm.prefSubs || '') }
    : null
  const token = relayTokenOf(url)
  let me = null
  try {
    const shaka = (await import('shaka-player')).default
    if (!shaka.Player.isBrowserSupported()) {
      webPlayer.error = 'drm'
      return
    }
    me = new shaka.Player(video)
    shakaPlayer = me
    const drmCfg = { servers: { [drm.keySystem]: drm.license } }
    // Shaka 5: drm.advanced is a dict keyed by key system (an array is
    // rejected outright) and its robustness fields are string arrays.
    // No serverCertificate: Chrome's CDM refuses Prime's cert with
    // InvalidStateError (Shaka 6004) and the licensor answers honest
    // challenges fine without it (proven 29-dic, 200 + usable keys).
    drmCfg.advanced = {
      [drm.keySystem]: {
        videoRobustness: ['SW_SECURE_DECODE'],
        audioRobustness: ['SW_SECURE_CRYPTO'],
      },
    }
    me.configure({ drm: drmCfg })
    me.getNetworkingEngine().registerRequestFilter((type, request) => {
      // the license rides the relay already (servers above); manifests and
      // segments get routed here once Shaka has expanded their templates
      if (type === shaka.net.NetworkingEngine.RequestType.LICENSE) return
      request.uris = request.uris.map((u) => routeToRelay(u, token))
    })
    me.addEventListener('error', (e) => {
      if (me !== shakaPlayer) return   // a stale player aborted by a new play
      const code = e?.detail?.code
      console.error('[vass] shaka error', code, e?.detail?.message || '')
      // Netflix sometimes refuses the license for a title it then serves
      // clear (EOL device policy): if the media is actually flowing, the
      // license complaint is decorative — don't wear the error chip.
      if (video.readyState >= HTMLMediaElement.HAVE_FUTURE_DATA && !video.paused) return
      // 6001/6002: this browser has no Widevine (headless chromium, some
      // Linux builds): say exactly that instead of a generic failure
      webPlayer.error = code === 6001 || code === 6002 ? 'drm-cdm' : 'drm'
    })
    me.addEventListener('trackschanged', () => { if (me === shakaPlayer) refreshDrmTracks() })
    me.addEventListener('texttrackschanged', () => { if (me === shakaPlayer) refreshDrmTracks() })
    me.addEventListener('trackchange', () => { if (me === shakaPlayer) refreshDrmTracks() })
    await me.load(url)
    if (me === shakaPlayer) refreshDrmTracks()
    video.play().catch(() => { /* autoplay blocked: the user presses play */ })
  } catch (e) {
    console.error('[vass] shaka failed to mount', e)
    if (me === shakaPlayer) webPlayer.error = 'drm'
  }
}

// Plugin HLS (RTVE and friends): hls.js except on Safari, which handles it
// natively. Segments already point at the VASS relay (headers handled there).
function createHls(url) {
  if (Hls.isSupported()) {
    const cfg = { lowLatencyMode: false, backBufferLength: 90 }
    // «from the beginning»: the relay already cut the playlist to the
    // program start, so the beginning of the window IS the start. Pin
    // hls.js to position 0 — a live player otherwise syncs to the live
    // edge, and seeking at MANIFEST_PARSED is useless (empty buffer, the
    // seek is a no-op hls.js then overrides with its own edge sync). The
    // trimmed playlists also carry #EXT-X-START:TIME-OFFSET for players
    // that read the tag; this pin covers hls.js directly.
    if (fromStart) cfg.startPosition = 0
    hlsPlayer = new Hls(cfg)
    const me = hlsPlayer
    hlsPlayer.on(Hls.Events.ERROR, (_e, data) => {
      if (me !== hlsPlayer || !data?.fatal) return
      if (data.type === Hls.ErrorTypes.NETWORK_ERROR) hlsPlayer.startLoad()
      else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) hlsPlayer.recoverMediaError()
      else webPlayer.error = 'hls'
    })
    hlsPlayer.attachMedia(video)
    hlsPlayer.on(Hls.Events.MANIFEST_PARSED, () => {
      video.play().catch(() => { /* autoplay blocked: let the user press play */ })
    })
    if (fromStart) {
      // belt and braces: once the buffer really exists, if anything still
      // dragged the playhead toward the live edge, snap it back to the cut
      hlsPlayer.once(Hls.Events.FRAG_BUFFERED, () => {
        const d = video?.duration
        if (video && video.currentTime > 1 && Number.isFinite(d) && d > 2) {
          try { video.currentTime = 0 } catch { /* detached */ }
        }
      })
    }
    hlsPlayer.loadSource(url)
  } else {
    video.src = url
    if (fromStart)
      video.addEventListener('loadedmetadata',
        () => { try { video.currentTime = 0 } catch { /* no window yet */ } },
        { once: true })
    video.play().catch(() => { /* autoplay blocked */ })
  }
}

function stopCacheWatch() {
  if (cacheTimer) { clearInterval(cacheTimer); cacheTimer = null }
}

// The backend remuxes in the background; once the MP4 with moov up front is
// ready, we switch to it (with Range → fast start) without losing position or playback.
function watchCache(key) {
  stopCacheWatch()
  cacheTimer = setInterval(async () => {
    try {
      const r = await fetch(`/play/cached/${key}`, { headers: { Range: 'bytes=0-0' } })
      if (r.status !== 200 && r.status !== 206) return
      stopCacheWatch()
      if (!video || !webPlayer.active) return
      // on live streams the element counts from startAt: the full file coming
      // in now is seeked from the real position
      const t = (liveStream ? startAt : 0) + video.currentTime
      const wasPlaying = !video.paused
      destroyTs()
      video.src = `/play/cached/${key}`
      video.addEventListener('loadedmetadata', () => {
        video.currentTime = t
        if (wasPlaying) video.play().catch(() => {})
      }, { once: true })
      video.load()
    } catch { /* server down or disconnect: keep streaming */ }
  }, 5000)
}

let tsUrl = ''
let tsRetried = false
let stallTimer = null    // freeze watchdog for the live stream
let stallSeen = -1
let stallStrikes = 0
let stallRebuilds = 0
let hbTick = 0

function stopStallWatch() {
  if (stallTimer) { clearInterval(stallTimer); stallTimer = null }
}

// diagnostic beacon: the server logs what the browser sees (so we don't depend
// on the user opening the console)
function dbg(ev, extra = {}) {
  try { api.post('/api/debug/webplayer',
                  { ev, now: new Date().toISOString().slice(11, 23), ...extra })
          .catch(() => {}) } catch { /* no session */ }
}

function bufState() {
  if (!video || !video.buffered.length) return { bufEnd: -1 }
  const t = video.currentTime || 0
  let end = 0
  for (let i = 0; i < video.buffered.length; i++)
    end = Math.max(end, video.buffered.end(i))
  return { t: +t.toFixed(1), bufEnd: +end.toFixed(1), ahead: +(end - t).toFixed(1),
           rs: video.readyState, paused: !!video.paused }
}

// mpegts.js sometimes stalls on direct TS without warning: the transmuxer
// (especially with a worker) stops flushing to MSE and the picture freezes
// while the connection stays alive. If data is flowing and playback is running
// but the clock doesn't advance for ~6 s, the player is rebuilt: the new
// input lands on a keyframe and hooks back in. After several rebuilds the
// error is declared.
function startStallWatch() {
  stopStallWatch()
  stallSeen = -1
  stallStrikes = 0
  stallTimer = setInterval(() => {
    hbTick = (hbTick + 1) % 3
    if (hbTick === 0 && tsPlayer && video && video.readyState >= 2)
      dbg('hb', bufState())   // heartbeat: shows when the buffer stops growing
    if (!video || !tsPlayer || video.paused || video.ended
        || video.readyState < 2 || !video.buffered.length) {
      stallSeen = -1
      stallStrikes = 0
      return
    }
    const t = video.currentTime || 0
    if (stallSeen >= 0 && t < stallSeen + 0.5) {
      stallStrikes++
      if (stallStrikes === 1) dbg('stall', bufState())
      if (stallStrikes < 3) return
      if (++stallRebuilds > 4) {
        webPlayer.error = 'ts'; dbg('stall-giveup', bufState())
        stopStallWatch()
        return
      }
      stallStrikes = 0
      console.warn('[vass] live stream frozen: rebuilding player',
                   { rebuild: stallRebuilds, t: t.toFixed(1) })
      dbg('rebuild', { ...bufState(), rebuild: stallRebuilds })
      destroyTs()          // also stops this timer
      createTs(tsUrl, true)
      return
    }
    stallStrikes = 0
    stallSeen = t
  }, 2000)
}

function createTs(url, autoplay = true) {
  tsUrl = url
  // no liveBufferLatencyChasing: with bursty streams (Dispatcharr), chasing
  // the live edge causes micro-stutters and jumps
  tsPlayer = mpegts.createPlayer(
    { type: 'mpegts', isLive: true, url },
    // enableWorker:false: the worker transmuxer stalls silently in some
    // browsers (Safari especially) and the picture freezes without an ERROR;
    // at 2 Mbps the main thread is plenty. liveSync:false: Dispatcharr delivers
    // TS in 1-1.5 s bursts and liveSync (ON by default) chases the live edge
    // by speeding up/slowing down the clock — with the edge jumping around
    // the player stalls (same family as liveBufferLatencyChasing, which was
    // already OFF for the same reason)
    { enableWorker: false, lazyLoadMaxDuration: 60, fixAudioTimestampGap: true,
      liveSync: false })
  const me = tsPlayer
  tsPlayer.on(mpegts.Events.ERROR, () => {
    // a player aborted by a new seek also throws NetworkError when its fetch
    // dies: if it is no longer the current one, ignore it (otherwise the bar
    // shows "playback error" as soon as you jump during a load)
    if (me !== tsPlayer) return
    dbg('ts-error', bufState())
    if (!tsRetried) {
      // the first attempt can fail due to a race with the previous session
      // (ffmpeg just killed on the server or a slow probe): one retry almost
      // always gets through without bothering the user
      tsRetried = true
      setTimeout(() => {
        if (me !== tsPlayer) return   // meanwhile another seek/stop arrived
        destroyTs()
        createTs(tsUrl, true)
      }, 1200)
      return
    }
    webPlayer.error = 'ts'
  })
  tsPlayer.attachMediaElement(video)
  tsPlayer.load()
  if (autoplay) tsPlayer.play()
  startStallWatch()
}

export function playWeb(url, title, via, duration = 0, cacheKey = '', start = 0,
                        preCut = false, drm = null) {
  stopWeb()
  // the detail card's hero (trailer/theme song) falls silent when the web
  // player speaks: no double audio (owner, 2-ene)
  window.dispatchEvent(new CustomEvent('vass:webplay'))
  webPlayer.active = true
  webPlayer.title = title
  webPlayer.via = via
  webPlayer.url = url
  webPlayer.error = ''
  webPlayer.currentTime = 0
  webPlayer.duration = duration || 0
  tsRetried = false
  stallRebuilds = 0
  // the relay already cut the HLS to the requested point (the token carries
  // it): the stream must start at its first segment, not at the live edge
  fromStart = !!preCut
  dbg('start', { via, url: url.slice(0, 140) })
  // Proxy TS and the normalized fMP4 from /files/ are "live" for the browser
  // but they are live streams: seek = restart the stream at the requested
  // point (start= on the server). Raw files are seeked natively
  liveStream = via === 'proxy' || (via === 'file' && url.includes('stream='))
    || (via === 'darrvod' && url.includes('oven=1'))   // re-encoded VOD
  webPlayer.seekable = liveStream && duration > 0
  // resumed start: on live the server cuts (the base URL stays clean for the
  // following seeks); on native, jump once metadata is available
  let src = url
  if (start > 0) {
    if (liveStream) {
      startAt = start
      webPlayer.currentTime = start
      src = url + (url.includes('?') ? '&' : '?') + 'start=' + Math.round(start)
    } else {
      pendingSeek = start
      webPlayer.currentTime = start
    }
  }
  if (cacheKey) watchCache(cacheKey)
  if (!video) return
  const isTs = via === 'proxy' || via === 'darr'
  const isHls = src.includes('.m3u8') || src.includes('fmt=m3u8')
  if (drm) {
    createShaka(src, drm)
  } else if (isTs && mpegts.isSupported()) {
    createTs(src)
  } else if (isHls) {
    createHls(src)
  } else {
    video.src = src
    video.play().catch(() => { /* autoplay blocked: the user presses play */ })
  }
  // webPlayer.playing will be set by the element's 'play' event
}

let subTrack = null
export function setSubTrack(url) {
  // Sidecar WebVTT for the <video>: Chrome ignores embedded subs in the MKV of
  // a Dispatcharr VOD; a <track> fixes it.
  if (subTrack) { subTrack.remove(); subTrack = null }
  if (!video || !url) return
  subTrack = document.createElement('track')
  subTrack.kind = 'subtitles'
  subTrack.srclang = 'es'
  subTrack.label = 'VASS'
  subTrack.default = true
  video.appendChild(subTrack)
  subTrack.src = url
  const t = video.textTracks[video.textTracks.length - 1]
  if (t) t.mode = 'showing'
}

export function stopWeb() {
  clearTimeout(seekT)
  destroyTs()
  destroyHls()
  destroyShaka()
  stopCacheWatch()
  setSubTrack('')
  if (video) { video.removeAttribute('src'); video.load() }
  startAt = 0
  pendingSeek = 0
  liveStream = false
  fromStart = false
  webPlayer.active = false
  webPlayer.playing = false
  webPlayer.title = ''
  webPlayer.url = ''
  webPlayer.error = ''
  webPlayer.seekable = false
  webPlayer.drm = false
}

export function togglePlay() {
  if (!video) return
  if (video.paused) video.play().catch(() => {})
  else video.pause()
}

let seekT = null
export function seekTo(sec) {
  if (!video || !webPlayer.seekable) return
  if (liveStream) {
    // live stream: cannot be scrubbed, it is relaunched at the requested point
    // (-ss on the ffmpeg input). A slight cut, same as Plex does with its
    // transcodings
    webPlayer.currentTime = sec
    webPlayer.error = ''   // a new jump clears the old attempt's error
    tsRetried = false      // and grants this session a fresh retry
    // coalesce: if several seeks arrive in a row (arrows, jittery slider),
    // we relaunch only once, and give the previous destroy() time to fully
    // tear down MSE before re-attaching the new player
    clearTimeout(seekT)
    const target = sec
    seekT = setTimeout(() => {
      const wasPlaying = !video.paused
      startAt = target
      if (webPlayer.via === 'proxy') {
        destroyTs()
        setTimeout(() => createTs(`${webPlayer.url}&start=${target.toFixed(1)}`, wasPlaying), 80)
      } else {
        // normalized file: the endpoint cuts with -ss wherever you tell it
        const base = webPlayer.url.replace(/[&?]start=[^&]*/, '')
        video.src = `${base}&start=${target.toFixed(1)}`
        video.load()
        if (wasPlaying) video.play().catch(() => {})
      }
    }, 100)
    return
  }
  video.currentTime = sec
}

export function setVolume(v) {
  webPlayer.volume = v
  localStorage.setItem('vass-webvolume', String(v))
  if (video) { video.volume = v; video.muted = v === 0; webPlayer.muted = v === 0 }
}

export function toggleMute() {
  webPlayer.muted = !webPlayer.muted
  if (video) video.muted = webPlayer.muted
}
