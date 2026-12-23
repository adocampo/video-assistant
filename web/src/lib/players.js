// Shared player state: list + "now playing" (polling).
import { reactive, ref, watch } from 'vue'
import { api } from './api'
import { playWeb, stopWeb, setSubTrack, webPlayer } from './webplayer'
import { drmFromPlay } from './drm'
import { browserCaps } from './caps'
import { i18n } from '../i18n'
import { reportWatch, resumeAt } from './watch'
import { startTask, endTask } from './tasks'
import { isLiveTarget } from './pluginficha'
import { sidecarSwap } from './subs'
import { wpOrderWebplayer } from './wporder'

export const players = ref([])
export const allPlayers = ref([])   // hidden ones included (settings page)
export const nowPlaying = ref([])
let timer = null

// Context of the last playback launched from this browser: the target (so it
// can be moved to another player) + metadata for the bar (title, subtitle
// line, poster). Persisted: survives page reloads.
export const playCtx = reactive(JSON.parse(localStorage.getItem('vass-playctx') || 'null')
  || { target: null, title: '', subtitle: '', thumb: '', art: '', audio: '', subs: '', playerId: null, duration: 0, meta: null })
if (playCtx.meta === undefined) playCtx.meta = null
if (playCtx.itemKey === undefined) playCtx.itemKey = ''
if (playCtx.watchKind === undefined) playCtx.watchKind = ''
// the pending webplayer order this tab launched (V2): {launchId, state} or
// null — the Echo is opening the order, this tab must not mount Shaka for
// it. V3/V4 consume it (stop scoping, now_playing merge); until then it is
// this tab's record of the order, kept honest on every switch.
if (playCtx.webplayer === undefined) playCtx.webplayer = null
// plugin HLS extras the play response carried: what the stream announces
// (tracks for the selectors), its rewind window and where we launched
if (playCtx.tracks === undefined) playCtx.tracks = null
if (playCtx.dvrSeconds === undefined) playCtx.dvrSeconds = 0
if (playCtx.startBack === undefined) playCtx.startBack = 0
// Ephemeral bar grouping (MA-style): extra players we send together with the
// primary one. Not an entity: it doesn't pollute the player list.
if (!Array.isArray(playCtx.group)) playCtx.group = []
function saveCtx() {
  try { localStorage.setItem('vass-playctx', JSON.stringify(playCtx)) } catch { /* full */ }
}

export function setGroup(ids) {
  playCtx.group = [...new Set(ids)]
  saveCtx()
}

// whom we send along with this player: if the command comes from the primary
// or from any ephemeral member, all travel (the server filters who supports it)
function withMembers(playerId) {
  const g = playCtx.group || []
  if (playerId === playCtx.playerId || g.includes(playerId))
    return [playCtx.playerId, ...g].filter((x) => x != null && x !== playerId)
  return []
}

// Effective members of the controlled player: if it is an entity group, its
// own; otherwise it plus the ephemerals marked on the bar
export function groupInfo() {
  const p = players.value.find((x) => x.id === playCtx.playerId) || null
  if (p?.kind === 'group') return { primary: p, ids: [...(p.members || [])] }
  const ids = [playCtx.playerId, ...(playCtx.group || [])].filter((x) => x != null)
  return { primary: p, ids: [...new Set(ids)] }
}

// Combined state of several players (what the bar paints when there is a
// group): playing if any is playing, paused if none is playing and one is
// paused; metadata of the active member
export function aggNow(ids) {
  const es = nowPlaying.value.filter((n) => ids.includes(n.id))
  if (!es.length) return null
  if (es.length === 1) return es[0]
  const playing = es.some((e) => e.playing)
  const paused = !playing && es.some((e) => e.paused)
  const first = es.find((e) => e.playing || e.paused) || es[0]
  const vols = es.map((e) => e.volume).filter((v) => v != null)
  return { ...first,
    state: playing ? 'playing' : paused ? 'paused' : '',
    playing, paused,
    supports_pause: es.some((e) => e.supports_pause),
    supports_seek: es.some((e) => e.supports_seek),
    supports_volume: es.some((e) => e.supports_volume),
    volume: vols.length ? vols.reduce((a, b) => a + b, 0) / vols.length : null,
    members: es.map((e) => e.name) }
}

export async function refreshPlayers() {
  try {
    allPlayers.value = await api.get('/api/players', { all: 1 })
  } catch { allPlayers.value = [] }
  players.value = allPlayers.value.filter((p) => !p.hidden)
}

export async function createPlayer(payload) {
  const p = await api.post('/api/players', payload)
  players.value = [...players.value, p]
  allPlayers.value = [...allPlayers.value, p]
  return p
}

export async function updatePlayer(id, patch) {
  const p = await api.put(`/api/players/${id}`, patch)
  const i = players.value.findIndex((x) => x.id === id)
  if (i >= 0) players.value[i] = p
  return p
}

export async function removePlayer(id) {
  await api.delete(`/api/players/${id}`)
  players.value = players.value.filter((x) => x.id !== id)
}

// Icon by type: standalone screen, group of screens, or this tab
export function playerIcon(p) {
  if (!p) return 'mdi-television'
  return p.kind === 'browser' ? 'mdi-web'
    : p.kind === 'group' ? 'mdi-television-classic'
    : 'mdi-television'
}

// Is this player active (playing or paused)? The Web one is checked on the
// <video> itself; external ones via the now_playing poll.
export function isActiveOn(p) {
  return p.kind === 'browser'
    ? webPlayer.active
    : !!nowPlaying.value.find((x) => x.id === p.id && (x.playing || x.paused))
}

export async function refreshNow() {
  try {
    const list = await api.get('/api/play/now')
    // we stamp when it arrived: the bar interpolates the position from there
    // (the server can only count between polls; the browser, live)
    const ts = Date.now()
    for (const n of list) n._posTs = ts
    nowPlaying.value = list
  } catch { nowPlaying.value = [] }
}

export function startNowPolling() {
  if (timer) return
  refreshPlayers()
  refreshNow()
  timer = setInterval(refreshNow, 5000)
  startWatchHb()
}

// --- Web player watch heartbeat ----------------------------------------------
// The <video> position is the only exact one we have: we send it every 15 s
// while playing and also on pause/stop (the "ended" arrives as a pause with
// the counter at the end, and the server turns it into "watched").
function reportWebPos() {
  if (!playCtx.itemKey) return
  const p = players.value.find((x) => x.id === playCtx.playerId)
  if (p?.kind !== 'browser') return
  // note: on stop, active is already false — the <video> counter stays where
  // it was and that is exactly the last heartbeat we want to send
  reportWatch({ itemKey: playCtx.itemKey, kind: playCtx.watchKind || 'movie',
                title: playCtx.title, thumb: playCtx.thumb || '',
                position: webPlayer.currentTime,
                duration: webPlayer.duration })
}
let hbTimer = null
function startWatchHb() {
  if (hbTimer) return
  hbTimer = setInterval(() => { if (webPlayer.playing) reportWebPos() }, 15000)
  watch(() => webPlayer.playing, (now, prev) => { if (prev && !now) reportWebPos() })
  watch(() => webPlayer.active, (now, prev) => { if (prev && !now) reportWebPos() })
}

// the default player is this tab's own (MA-style)
export function defaultPlayer() {
  return players.value.find((p) => p.kind === 'browser') || players.value[0] || null
}

export async function playOn(playerId, target, audio = '', subs = '', meta = {}, start = 0) {
  // the send can take a while (remux, encoding, burned-in subs): the global
  // bar shows it even if the user switches sections meanwhile
  const pname = players.value.find((p) => p.id === playerId)?.name || `#${playerId}`
  startTask('send', i18n.global.t('play.sendingTo', { player: pname }))
  try {
    return await playOnInner(playerId, target, audio, subs, meta, start)
  } finally {
    endTask('send')
  }
}

// idempotency key of the logical request (§5): a repeat of the same
// gesture returns the same webplayer order instead of doubling it. Each
// play gesture is a new logical request (a new key).
function requestId() {
  return globalThis.crypto?.randomUUID
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.random().toString(36).slice(2)}`
}

// --- the pending remote order (§V4.1) ----------------------------------------
// This tab launched a webplayer order on another screen. Its record (launch
// id + destination + state) is kept honest by polling the order's PUBLIC
// state — no content data rides it — and an order that never reached its
// first frames and gets abandoned is closed with its scoped stop (W4: the
// command carries the order's id; a stale/unknown one is refused there).

// close an abandoned pre-play order. An order already PLAYING is a
// playback like any other destination's: it is left alone (§V4.3). A
// failure here is not fatal: the order expires on its own (§5 deadlines).
function closePendingOrder() {
  const w = playCtx.webplayer
  if (!w || !w.launchId || !w.playerId) return
  if (w.state === 'playing' || w.state === 'paused') return
  api.post('/api/play/stop', { player_id: w.playerId,
                               launch_id: w.launchId }).catch(() => {})
}

// keep the record honest while the order lives: poll its state (opening →
// loading → playing/paused → terminal). On a terminal state
// the record is cleared, and an error keeps its reason visible (§V4.4).
let orderTimer = null
const ORDER_TERMINAL = ['stopped', 'error']
function startOrderWatch() {
  if (orderTimer) return
  orderTimer = setInterval(async () => {
    const w = playCtx.webplayer
    if (!w || !w.launchId) { stopOrderWatch(); return }
    let s
    try { s = await api.get(`/api/webplayer/${w.launchId}/state`) }
    catch { return }   // network loss: the order's own deadlines are the backstop
    if (s.state === w.state) return
    w.state = s.state
    if (ORDER_TERMINAL.includes(s.state)) {
      if (s.state === 'error' && s.error) {
        window.dispatchEvent(new CustomEvent('vass:toast', {
          detail: i18n.global.t('play.webplayerFailed',
                                { player: playerName(w.playerId),
                                  error: s.error }),
        }))
      }
      playCtx.webplayer = null
      stopOrderWatch()
    }
  }, 5000)
}
function stopOrderWatch() {
  if (orderTimer) { clearInterval(orderTimer); orderTimer = null }
}
function playerName(id) {
  return players.value.find((x) => x.id === id)?.name || `#${id}`
}

async function playOnInner(playerId, target, audio, subs, meta, start) {
  const r = await api.post('/api/play',
    { player_id: playerId, target, audio, subs, caps: browserCaps(),
      members: withMembers(playerId), start: Math.round(start || 0),
      watch_kind: meta.watchKind || '', request_id: requestId() })
  if (playerId !== playCtx.playerId) playCtx.group = []   // changing target ungroups
  if (r.browser) {
    // startTrimmed: the relay already cut the HLS (DVR «from the beginning»):
    // the stream starts at the requested point, the <video> must not seek.
    // drm: the resolve declared a licensor — the web player mounts Shaka
    const drm = drmFromPlay(r)
    if (drm) {
      // the ficha's language pick rides on the DRM announcement: Shaka
      // preselects it once its own track lists exist (the card's index is
      // meaningless to Shaka, the language tag is what bridges them)
      if (meta.prefAudio) drm.prefAudio = String(meta.prefAudio)
      if (meta.prefSubs) drm.prefSubs = String(meta.prefSubs)
    }
    playWeb(r.url, r.title, r.via, r.duration, r.cacheKey || '', r.start || 0,
            !!r.startTrimmed, drm)
    // the chosen subtitle may ride a sidecar VTT — the plugin's announcement
    // (the relay already routed it through itself) or the Dispatcharr
    // recipe: it mounts over the stream that just started
    const s = (r.tracks?.subs || []).find((x) => String(x.index) === String(subs))
    setSubTrack(s?.vtt || meta.subsVtt || '')
    // this tab moved to its own web player: an order that never reached its
    // first frames on ANOTHER destination is abandoned — close it with its
    // scoped stop. One already playing keeps playing (§V4.3).
    closePendingOrder()
    playCtx.webplayer = null
  }
  else if (r.via === 'webplayer') {
    // remote order (V2/V4): the Echo opens VA's launch page — this tab must
    // not mount Shaka nor declare playing. The response only arrives on a
    // SUCCESSFUL launch: a failed one throws before here, so a previous
    // playback is never cut by an error of the launch itself. The order's
    // id and destination are kept (no secrets: a launch_id identifies, it
    // never grants) so the bar can show «opening»/«approving» and the
    // pending-order watch can keep the record honest (§V4.1).
    stopWeb()
    playCtx.webplayer = { launchId: r.launch_id, playerId,
                          state: r.state || 'opening' }
    startOrderWatch()
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: i18n.global.t('play.webplayerOpening',
                            { title: r.title || '', player: r.player }),
    }))
  }
  else {
    // switching to an external player for this tab's video: a pending
    // webplayer order that never reached its first frames is abandoned —
    // close it with its scoped stop (W4: the command carries the order's
    // id, so a stale/unknown order is refused there, never guessed here).
    // An order already PLAYING is a playback like any other destination's:
    // it keeps playing, untouched (§V4.3).
    closePendingOrder()
    stopWeb()
    playCtx.webplayer = null
  }
  playCtx.target = target
  playCtx.audio = audio
  playCtx.subs = subs
  playCtx.duration = r.duration || 0
  playCtx.playerId = playerId
  playCtx.title = meta.title || r.title || ''
  playCtx.subtitle = meta.subtitle || ''
  playCtx.thumb = meta.thumb || ''
  playCtx.art = meta.art || ''
  playCtx.itemKey = r.item_key || ''
  playCtx.watchKind = meta.watchKind || ''
  playCtx.tracks = r.tracks || null
  playCtx.dvrSeconds = r.dvr_seconds || 0
  playCtx.startBack = Math.round(start || 0)
  // TMDB detail for loose files: the expanded bar paints it just like the
  // Plex one (this time it comes from the API, not the media server)
  playCtx.meta = meta.ficha || null
  saveCtx()
  if (r.subsPending) {
    // the requested subs are being extracted: this time they go without them
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: i18n.global.t('play.subsPending'),
    }))
  }
  // in groups, if some member didn't respond the rest did: notify
  if (r.errors?.length) {
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: i18n.global.t('play.groupPartial', { errors: r.errors.join('; ') }),
    }))
  }
  return r
}

// Play a plugin item ({ref, title, poster…}): the kind='plugin' target is
// resolved by the backend (registry.resolve) and served through its relay.
// Used by search and plugin sources in Browse — same gesture as native.
// opts.audio / opts.subs: track chosen on the detail page (master index or
// language); they travel as aindex/sindex travel for devices.
// opts.q: resolution chosen on the detail page (a height the resolve
// announced): the core rides it back to the plugin as ?q= on the master URL.
// opts.start: seconds back from the live edge to launch at (the relay cuts
// the DVR window there); opts.programStart / opts.programEnd: epoch seconds
// of the airing on air — the target carries them so the bar can offer «from
// the beginning» and paint the program's real progress on live.
export async function playPluginItem(provider, item, opts = {}) {
  const p = opts.player || players.value.find((x) => x.id === playCtx.playerId)
                || defaultPlayer()
  if (!p) throw new Error(i18n.global.t('players.none'))
  const target = { kind: 'plugin', provider, ref: item.ref,
                   title: item.title, duration: item.duration
                   || Math.round((item.duration_ms || 0) / 1000) }
  if (opts.q) target.q = String(opts.q)
  // the item's own live flag rides with the target: the hot swap needs it to
  // know whether position counts back from the edge (live) or from the
  // start (the plugin's VOD file)
  if (item.live || opts.programStart) target.live = 1
  if (opts.programStart) target.program_start = Math.round(opts.programStart)
  if (opts.programEnd) target.program_end = Math.round(opts.programEnd)
  const meta = { title: item.title,
                 subtitle: item.program || item.channel || '',
                 thumb: item.poster || '',
                 prefAudio: opts.prefAudio || '', prefSubs: opts.prefSubs || '' }
  const r = await playOn(p.id, target, opts.audio || '', opts.subs || '',
                         meta, Math.max(0, Math.round(opts.start || 0)))
  if (r.via !== 'webplayer') {
    // a webplayer order is «opening» on the Echo, not «playing» here:
    // playOnInner already announced it with its own toast
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: i18n.global.t('play.started', { title: r.title, player: r.player }),
    }))
  }
  return r
}

// Play the last target on another player (the "Players" sheet): it also
// carries the position we were at — changing sofa is not starting over
export async function switchTo(playerId) {
  if (!playCtx.target) return Promise.reject(new Error('nothing to play'))
  let start = resumeAt(playCtx.itemKey)
  if (webPlayer.active && webPlayer.playing) start = Math.round(webPlayer.currentTime)
  return playOn(playerId, playCtx.target, playCtx.audio, playCtx.subs,
    { title: playCtx.title, subtitle: playCtx.subtitle, thumb: playCtx.thumb,
      art: playCtx.art, ficha: playCtx.meta, watchKind: playCtx.watchKind }, start)
}

// --- hot track swap and «from the beginning» ---------------------------------
// Changing audio/subs mid-stream is relaunching the SAME target with the new
// pick at the point we were: for the viewer the change is hot. Live (plugin
// HLS) counts seconds behind the edge — the relay cuts its DVR window there;
// VOD (Plex, files, Dispatcharr VOD) counts from the item's start, and the
// reload resumes at that same position (±1 s).

function ctxMeta() {
  return { title: playCtx.title, subtitle: playCtx.subtitle, thumb: playCtx.thumb,
           art: playCtx.art, ficha: playCtx.meta, watchKind: playCtx.watchKind }
}

// seconds behind the live edge of what's playing: the web player measures
// them on its own clock (hls.js counts the DVR window); dumb devices stay
// exactly where we launched them (startBack is constant behind the edge)
export function currentBack() {
  const p = players.value.find((x) => x.id === playCtx.playerId)
  if (p?.kind === 'browser' && webPlayer.active) {
    const d = webPlayer.duration
    if (Number.isFinite(d) && d > 0 && webPlayer.currentTime > 0)
      return Math.max(0, Math.round(d - webPlayer.currentTime))
  }
  return playCtx.startBack || 0
}

// seconds from the item's start (VOD): the web player reads its own <video>
// to the second; for a dumb device the bar's estimated clock is the best we
// know (position + what it played since the last poll)
export function currentPosition() {
  const p = players.value.find((x) => x.id === playCtx.playerId)
  if (p?.kind === 'browser' && webPlayer.active)
    return Math.max(0, Math.round(webPlayer.currentTime || 0))
  const n = nowPlaying.value.find((x) => x.id === playCtx.playerId)
  if (n && n.position != null)
    return Math.round(n.position +
      (n.playing ? (Date.now() - (n._posTs || Date.now())) / 1000 : 0))
  return 0
}

// the hot swap the owner asked for: stop, relaunch the same destination with
// the new tracks and start = where we were, whatever the origin. Live (plugin
// HLS) counts seconds behind the edge — the relay cuts its DVR window there;
// VOD (Plex, files, Dispatcharr VOD) counts from the item's start, and the
// reload resumes at that same position (±1 s). A sidecar subtitle on the web
// player doesn't even need the relaunch: the <track> mounts over the stream
// that's already playing (lib/subs.js decides).
export async function switchTracks(audio, subs) {
  // V5: a live webplayer order changes tracks on its own page — the command
  // rides scoped to the order's launch_id (forced Shaka selection, the same
  // switch the relay does on an HLS master). No relaunch, no new order, no
  // second seat: the screen keeps playing while it switches.
  const wl = webLaunchFor(playCtx.playerId)
  if (wl) {
    // «por defecto» (valor vacío) has no hot equivalent on the page (Shaka
    // keeps the forced selection): it never travels, so the popup's no-op
    // never becomes a 400. A real choice on one kind rides alone.
    const a = String(audio ?? '')
    const s = String(subs ?? '')
    if (!a && !s) return
    await api.post('/api/play/tracks',
      { player_id: playCtx.playerId, launch_id: wl,
        audio: a, subs: s })
    if (a) playCtx.audio = a
    if (s) playCtx.subs = s
    saveCtx()
    refreshNow()
    return
  }
  if (!playCtx.target) return
  const p = players.value.find((x) => x.id === playCtx.playerId)
  const mount = sidecarSwap(playCtx.tracks, playCtx.subs, subs,
                            String(audio || '') !== (playCtx.audio || ''),
                            p?.kind === 'browser' && webPlayer.active)
  if (mount !== null) {
    setSubTrack(mount)
    playCtx.subs = String(subs ?? '')
    saveCtx()
    return
  }
  const live = isLiveTarget(playCtx.target, playCtx.dvrSeconds)
  const meta = ctxMeta()
  return playOn(playCtx.playerId, playCtx.target, audio, subs, meta,
                live ? currentBack() : currentPosition())
}

// «watch from the beginning»: from the program start when the guide knows
// it, else from the oldest the DVR window keeps; the server caps to the
// window, so an over-long program just starts at the oldest available
export async function startFromBeginning() {
  if (!playCtx.target) return
  const ps = Number(playCtx.target.program_start) || 0
  const start = ps ? Math.max(0, Math.round(Date.now() / 1000 - ps))
                   : (playCtx.dvrSeconds || 0)
  return playOn(playCtx.playerId, playCtx.target, playCtx.audio, playCtx.subs,
                ctxMeta(), start)
}

// change the default target without playing anything (group from the bar)
export function setActivePlayer(id) {
  playCtx.playerId = id
  saveCtx()
}

// A failed control leaves a visible error (§V4.4): the state is confirmed
// by telemetry (the next poll / the order's own deadlines), but the user
// hears NOW that the screen didn't take the command.
function controlErrors(r) {
  const errs = []
  if (r?.control_error) errs.push(String(r.control_error))
  for (const e of (r?.errors || [])) errs.push(String(e))
  return errs
}
function toastControlErrors(r) {
  const errs = controlErrors(r)
  if (!errs.length) return
  window.dispatchEvent(new CustomEvent('vass:toast', {
    detail: i18n.global.t('play.controlFailed', { errors: errs.join('; ') }),
  }))
}

export async function stopOn(playerId) {
  const p = players.value.find((x) => x.id === playerId)
  if (p?.kind === 'browser') stopWeb()
  markControlled(playerId, 'idle')
  try {
    const r = await api.post('/api/play/stop',
      { player_id: playerId, members: withMembers(playerId) })
    toastControlErrors(r)
    return r
  } finally { refreshNow() }
}

// The HA action is almost instant, but the icon came from the now_playing
// poll (5 s): it looks slow. We change the local state on press (optimistic)
// and the background poll only corrects the truth.
function markOne(playerId, state) {
  const n = nowPlaying.value.find((x) => x.id === playerId)
  if (!n) return
  // on freeze (pause/stop), the position stays at the current interpolated
  // point, not the last poll's: otherwise the bar would jump backwards
  if (n.position != null && n.playing) {
    n.position = Math.round(n.position + (Date.now() - (n._posTs || Date.now())) / 1000)
  }
  n._posTs = Date.now()
  n.state = state
  n.playing = state === 'playing'
  n.paused = state === 'paused'
}
// the command reaches the primary and all controlled ones (entity or ephemeral group)
function markControlled(playerId, state) {
  const ids = new Set([playerId, ...withMembers(playerId)])
  if (playerId === playCtx.playerId) for (const i of groupInfo().ids) ids.add(i)
  for (const id of ids) markOne(id, state)
}

export async function pauseOn(playerId) {
  markControlled(playerId, 'paused')
  try {
    const r = await api.post('/api/play/pause',
      { player_id: playerId, members: withMembers(playerId) })
    toastControlErrors(r)
    return r
  } finally { refreshNow() }
}

export async function resumeOn(playerId) {
  markControlled(playerId, 'playing')
  try {
    const r = await api.post('/api/play/resume',
      { player_id: playerId, members: withMembers(playerId) })
    toastControlErrors(r)
    return r
  } finally { refreshNow() }
}

// Seek on dumb players (the Show): the server stops and relaunches with an
// offset. Optimistic: the bar jumps to the target while the proxy starts;
// each member's estimated position travels with it or the poll would send it
// back to the old point. V5: when the destination is a webplayer screen the
// seek is scoped to its live order — the page seeks itself (no relaunch, no
// buffering flip: the same instance keeps playing).
function webLaunchFor(playerId) {
  const w = playCtx.webplayer
  if (w && w.launchId && w.playerId === playerId) return w.launchId
  const n = nowPlaying.value.find((x) => x.id === playerId)
  const wp = wpOrderWebplayer(n?.webplayer)
  return wp?.launchId || ''
}

export async function seekOn(playerId, position) {
  const lid = webLaunchFor(playerId)
  const ids = new Set([playerId, ...withMembers(playerId)])
  if (playerId === playCtx.playerId) for (const i of groupInfo().ids) ids.add(i)
  for (const id of ids) {
    const n = nowPlaying.value.find((x) => x.id === id)
    if (n && n.position != null) {
      n.position = Math.round(position)
      n._posTs = Date.now()
      // the device will go through loading for a few seconds: we paint
      // buffering right away so the bar doesn't collapse before the first
      // poll. A webplayer page doesn't: it just moves.
      if (!lid) {
        n.state = 'buffering'
        n.playing = true
        n.paused = false
      }
    }
  }
  try {
    return await api.post('/api/play/seek',
      { player_id: playerId, position: Math.round(position),
        members: withMembers(playerId), launch_id: lid })
  } finally { refreshNow() }
}

// volume: with a group the level goes to the primary and members; solo=true
// is the individual slider of the volume sheet (it doesn't drag the others)
export async function setVolOn(playerId, level, solo = false) {
  return api.post('/api/play/volume',
    { player_id: playerId, level, members: solo ? [] : withMembers(playerId) })
}
