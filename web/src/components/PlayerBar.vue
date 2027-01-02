<script setup>
// Single Music-Assistant-style playback bar: fanart + title on the left (the
// bar's background is the fanart itself, blurred), central controls with big
// play + stop and progress below, and volume and player on the right with
// popups anchored right above their icons. It serves both the Web player and
// external ones (HA sensors): the latter support pause/resume and volume if
// their config declares them (the Show, via HA).
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  players, nowPlaying, stopOn, playCtx, pauseOn, resumeOn, seekOn, playerIcon,
  groupInfo, aggNow, refreshNow,
} from '../lib/players'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import {
  webPlayer, attachVideo, togglePlay, seekTo, setVolume, toggleMute, stopWeb,
  setDrmTrack,
} from '../lib/webplayer'
import { wpOrderWebplayer } from '../lib/wporder'
import VolumePopup from './VolumePopup.vue'
import PlayersPopup from './PlayersPopup.vue'
import GroupPopup from './GroupPopup.vue'
import TracksPopup from './TracksPopup.vue'
import BrandIcon from './BrandIcon.vue'

const { t } = useI18n()
const videoEl = ref(null)
const expanded = ref(false)
// popups: one per context (collapsed bar / web fullscreen / external fullscreen)
const volD = ref(false)
const playD = ref(false)
const groupD = ref(false)
const trackD = ref(false)
const fsVolD = ref(false)
const fsPlayD = ref(false)
const fsTrackD = ref(false)
const extPlayD = ref(false)
const extGroupD = ref(false)
const extTrackD = ref(false)

onMounted(() => attachVideo(videoEl.value))
onUnmounted(() => attachVideo(null))

// --- where is this playing? ---
const browserPlayer = computed(() =>
  players.value.find((p) => p.kind === 'browser') || { name: 'Web', kind: 'browser' })
const extNow = computed(() => {
  const es = nowPlaying.value.filter((n) =>
    (n.playing || n.paused) && n.kind !== 'browser')
  if (!es.length) return null
  // if we control a group (entity or ephemeral), the bar shows the combined
  // state of our members, not the first member that shows up
  const ids = groupInfo().ids
  const mine = es.filter((n) => ids.includes(n.id))
  const pick = mine.length ? mine : es
  return pick.length > 1 ? aggNow(pick.map((n) => n.id)) : pick[0]
})
const isWeb = computed(() => webPlayer.active)
const active = computed(() => isWeb.value || !!extNow.value)
// a live webplayer order (§V4.2/§V4.3): while it exists the order owns the
// bar — its state (opening, loading) is what the screen is doing,
// even before the first frames. The server's merge is the truth; this tab's
// own record (set at launch) fills the gap until the poll catches up.
const wpOrder = computed(() => {
  const ids = groupInfo().ids
  // careful: techo5 entries always carry the webplayer *config* dict
  // (enabled/installed/…) — only an entry with an order id is a live order.
  // Treating the config as an order left the bar mourning the last title
  // with its poster at 0:00 after every stop (the owner's ghost, 27-dic).
  const es = nowPlaying.value.filter((n) => n.webplayer
    && (n.webplayer.launch_id || n.webplayer.launchId) && n.kind !== 'browser')
  if (es.length) {
    const mine = es.filter((n) => ids.includes(n.id))
    const src = (mine.length ? mine : es)[0]
    // the server's merge speaks snake_case (launch_id): normalize at the
    // entry so every consumer sees launchId (live-test bug: /undefined)
    return { ...src, webplayer: wpOrderWebplayer(src.webplayer) }
  }
  const w = playCtx.webplayer
  if (w && w.launchId) {
    const p = players.value.find((x) => x.id === playCtx.playerId)
    return { id: playCtx.playerId, kind: p?.kind || '', name: p?.name || '',
             webplayer: wpOrderWebplayer(w), playing: false, paused: false }
  }
  return null
})
// the order's state in the app's language (never embedded prose)
const wpStateLabel = computed(() => {
  const st = wpOrder.value?.webplayer?.state || ''
  return st ? t(`play.webplayerState.${st}`) : ''
})
// player the bar controls: the selected one if something belongs to it (itself
// or its group), else the one playing elsewhere, else the browser
const activePlayer = computed(() => {
  const sel = players.value.find((p) => p.id === playCtx.playerId) || null
  if (sel?.kind === 'group') return sel
  if (isWeb.value && sel?.kind === 'browser') return sel
  if (extNow.value) {
    if (sel && groupInfo().ids.includes(extNow.value.id)) return sel
    return extNow.value
  }
  return sel || browserPlayer.value
})
// how many devices obey the remote: 1 solo, N grouped
const groupCount = computed(() => {
  const ap = activePlayer.value
  if (!ap) return 1
  const ent = players.value.find((p) => p.id === ap.id)
  if (ent?.kind === 'group') return (ent.members || []).length || 1
  if (ap.id === playCtx.playerId) return 1 + (playCtx.group || []).length
  return 1
})
// entries for the volume sheet: one slider per controlled member
const volMembers = computed(() => {
  const ap = activePlayer.value
  let ids
  const ent = players.value.find((p) => p.id === ap?.id)
  if (ent?.kind === 'group') ids = ent.members || []
  else if (ap && ap.id === playCtx.playerId) ids = groupInfo().ids
  else ids = ap ? [ap.id] : []
  return ids.map((id) => {
    const p = players.value.find((x) => x.id === id)
    const entry = nowPlaying.value.find((n) => n.id === id)
    return { id, name: p?.name || entry?.name || `#${id}`,
             web: p?.kind === 'browser', entry }
  })
})
const shownTitle = computed(() =>
  isWeb.value ? webPlayer.title : (extNow.value?.title || playCtx.title))
const shownSub = computed(() => isWeb.value ? '' : (extNow.value?.name || ''))
const leftArt = computed(() => playCtx.art || playCtx.thumb)
watch(active, (a) => { if (!a) expanded.value = false })

// --- tracks of what's playing: plugin relays announce them live, VOD copies
// (Plex, files, Dispatcharr VOD) announce them at play time and the session
// echoes them through /play/now. The button is there whenever something
// plays: where the content announces nothing to change the popup shows no
// selectors (and no inventions), but the mechanism doesn't disappear
const trackInfo = computed(() => {
  if (isWeb.value) {
    // DRM: the MPD carries its own tracks and Shaka switches them in the
    // browser — the popup drives that instead of the Kodi-side relaunch path
    if (webPlayer.drm && webPlayer.tracks)
      return { tracks: webPlayer.tracks, audio: '', subs: '', dvr: 0, programStart: 0 }
    if (!playCtx.target) return null
    return { tracks: playCtx.tracks || null, audio: playCtx.audio,
             subs: playCtx.subs, dvr: playCtx.dvrSeconds,
             programStart: playCtx.target?.program_start || 0 }
  }
  const n = extNow.value
  if (!n) return null
  return { tracks: n.tracks || null, audio: n.audio || '', subs: n.subs || '',
           dvr: n.dvr_seconds || 0, programStart: n.program_start || 0 }
})

// handle of the popup when Shaka is driving: current selections + switcher
const drmTrackCtl = computed(() => {
  if (!isWeb.value || !webPlayer.drm || !webPlayer.tracks) return null
  const active = (list) => (list || []).find((x) => x.active)
  const a = active(webPlayer.tracks.audio)
  const s = active(webPlayer.tracks.subs)
  return {
    audio: a ? String(a.index) : '',
    subs: s ? String(s.index) : 'none',
    pick: (kind, v) => setDrmTrack(kind, v),
  }
})

// --- centering the preview over the progress bar ---
// The bar's central area doesn't land in the window's center (the meta on the
// left and the icons on the right have different widths), so we measure its
// real center and place the stage there. ResizeObserver: the width changes
// as the title/player fill up or the drawer folds.
const centerEl = ref(null)
const stageLeft = ref(null)
let centerRO = null
function centerStage() {
  const el = centerEl.value
  // offsetParent: a bar hidden by the mobile rules has no layout to measure
  if (!el || !el.offsetParent) return
  const r = el.getBoundingClientRect()
  stageLeft.value = r.left + r.width / 2
}
watch(active, () => nextTick(centerStage))
// when the fullscreen closes the bar's center is recomputed: while expanded
// the center column is hidden (centerEl is null and centerStage skips), so
// without this the mini-stage would reopen at a stale position — the old
// orientation's bar width included (owner: «no siempre se queda centrado»)
watch(expanded, (on) => {
  // no scroll rail in fullscreen (desktop owner, 2-ene): the page behind is
  // taller than the screen, and both the Fullscreen API and the in-app mode
  // would happily show its scrollbar down the right edge
  document.documentElement.style.overflow = on ? 'hidden' : ''
  document.body.style.overflow = on ? 'hidden' : ''
  nextTick(centerStage)
})
onMounted(() => {
  centerStage()
  centerRO = new ResizeObserver(centerStage)
  if (centerEl.value) centerRO.observe(centerEl.value)
  window.addEventListener('resize', centerStage)
})
onUnmounted(() => {
  centerRO?.disconnect()
  window.removeEventListener('resize', centerStage)
})
const stageStyle = computed(() =>
  stageLeft.value && !(expanded.value && isWeb.value)
    ? { left: stageLeft.value + 'px' } : {})

function stopAll() {
  if (isWeb.value) {
    const p = players.value.find((x) => x.kind === 'browser')
    if (p) stopOn(p.id)   // stopOn also calls stopWeb for the browser
    else stopWeb()
  } else if (extNow.value) stopOn(extNow.value.id)
  else if (wpOrder.value) stopOn(wpOrder.value.id)   // cancel the order
  // safety net: if the command through the primary didn't reach some member
  // (e.g. Web was still playing), stop it here
  if (playCtx.group?.length) {
    for (const id of [playCtx.playerId, ...playCtx.group]) {
      const n = nowPlaying.value.find((x) => x.id === id)
      if (n?.playing || n?.paused) stopOn(id)
    }
  }
  if (webPlayer.active) stopWeb()
}

// big button: play/pause on Web; pause/resume on externals that support it
// (the Show); stop where the device has no pause (generic ones).
// With a group it rules on the COMBINED state: pause everything or resume
// everything — if each device looked at its own state, one paused and one
// playing would flip the button's meaning on every press.
function groupPlaying() {
  return !!extNow.value?.playing || (isWeb.value && webPlayer.playing)
}
function bigBtn() {
  if (groupCount.value > 1) {
    const pause = groupPlaying()
    if (isWeb.value && webPlayer.playing === pause) togglePlay()
    if (!extNow.value) return
    if (pause) { if (!extNow.value.paused) pauseOn(extNow.value.id) }
    else { if (!extNow.value.playing) resumeOn(extNow.value.id) }
    return
  }
  if (isWeb.value) togglePlay()
  else if (extNow.value?.supports_pause) {
    if (extNow.value.paused) resumeOn(extNow.value.id)
    else pauseOn(extNow.value.id)
  } else stopAll()
}
const bigIcon = computed(() => {
  if (groupCount.value > 1) return groupPlaying() ? 'mdi-pause' : 'mdi-play'
  if (isWeb.value) return webPlayer.playing ? 'mdi-pause' : 'mdi-play'
  if (!active.value) return 'mdi-play'
  return extNow.value?.supports_pause
    ? (extNow.value.paused ? 'mdi-play' : 'mdi-pause')
    : 'mdi-stop'
})
const bigTitle = computed(() => {
  if (groupCount.value > 1) return groupPlaying() ? t('play.pause') : t('play.resume')
  if (isWeb.value) return webPlayer.playing ? t('play.pause') : t('play.play')
  if (!active.value) return t('play.play')
  if (extNow.value?.supports_pause) return extNow.value.paused ? t('play.resume') : t('play.pause')
  return t('play.stop')
})

// --- detail of the external 'now playing': poster + Plex detail when expanded ---
const fullDetail = ref(null)
let fullKey = ''
// the TMDB detail of a loose file (playCtx.meta) is disguised as a Plex
// detail: the expanded bar doesn't need to know where each field came from
function fichaFromFile(m) {
  if (!m) return null
  const ep = m.type === 'episode'
  return {
    kind: ep ? 'episode' : 'movie',
    title: ep ? (m.episode_title || m.title) : m.title,
    grandparentTitle: ep ? m.title : '',
    parentTitle: ep ? m.title : '',
    parentIndex: m.season,
    index: m.episode,
    year: m.year,
    genre: m.genres || [],
    summary: m.overview,
    rating: m.rating,
    thumb: m.poster, // absolute CDN URL: fichaPoster passes it straight through
    duration: 0,
    guids: m.tmdb_id ? [`tmdb://${m.tmdb_id}`] : [],
    library_id: null,
  }
}
watch([expanded, active], async ([ex, ac]) => {
  if (!(ex && ac && !isWeb.value)) return
  const tg = playCtx.target
  if (tg?.kind === 'file') {
    fullKey = ''
    fullDetail.value = fichaFromFile(playCtx.meta)
    return
  }
  // darr VOD shares the Plex detail route (/api/libraries/{lib}/item/{rk}):
  // the TMDB-enriched detail comes out the same shape
  if (tg?.kind !== 'plex' && tg?.kind !== 'darrvod') { fullDetail.value = null; fullKey = ''; return }
  const key = `${tg.lib_id}:${tg.rating_key}`
  if (fullKey === key) return
  fullKey = key
  try { fullDetail.value = await api.get(`/api/libraries/${tg.lib_id}/item/${tg.rating_key}`) }
  catch { fullDetail.value = null }
}, { immediate: true })
const fichaPoster = computed(() => {
  const d = fullDetail.value
  if (!d) return ''
  if ((d.thumb || '').startsWith('http')) return d.thumb // TMDB CDN, no proxy
  return imgUrl(d.library_id ?? playCtx.target?.lib_id, d.thumb)
})
const fichaTitle = computed(() =>
  fullDetail.value?.grandparentTitle || fullDetail.value?.title || '')
const fichaEp = computed(() => {
  const d = fullDetail.value
  if (!d || d.kind !== 'episode') return ''
  const te = `T${String(d.parentIndex ?? 0).padStart(2, '0')} · E${String(d.index ?? 0).padStart(2, '0')}`
  return [d.parentTitle, te].filter(Boolean).join(' · ')
})
const fichaMeta = computed(() => {
  const d = fullDetail.value
  if (!d) return []
  return [
    d.year,
    (d.genre || []).slice(0, 3).join(', '),
    d.contentRating,
    fmtDuration(d.duration),
  ].filter(Boolean)
})
// links from Plex GUIDs (imdb://, tmdb://) with their score: the same logo
// chips as on the detail pages (TMDB leads with the rating the item already
// brings; IMDb and RT come from OMDb/RT via the tmdb_id)
const fichaRatings = ref({})
watch(fullDetail, async (d) => {
  fichaRatings.value = {}
  const g = (d?.guids || []).find((x) => x.startsWith('tmdb://'))
  if (!g) return
  const kind = d.kind === 'episode' || d.kind === 'show' ? 'tv' : 'movie'
  try {
    fichaRatings.value = await api.get(`/api/tmdb/ratings/${kind}/${g.slice(7)}`)
  } catch { /* no external ratings */ }
})
const fichaChips = computed(() => {
  const d = fullDetail.value
  if (!d) return []
  const g = d.guids || []
  const r = fichaRatings.value
  const out = []
  const tmdb = g.find((x) => x.startsWith('tmdb://'))
  if (tmdb && d.rating)
    out.push({ brand: 'tmdb', label: 'TMDB',
               href: `https://www.themoviedb.org/${d.kind === 'episode' ? 'tv' : 'movie'}/${tmdb.slice(7)}`,
               score: Number(d.rating).toFixed(1) })
  if (r.imdb) {
    const imdb = g.find((x) => x.startsWith('imdb://'))
    out.push({ brand: 'imdb', label: 'IMDb',
               href: imdb ? `https://www.imdb.com/title/${imdb.slice(7)}/` : '',
               score: r.imdb.score, sub: r.imdb.votes })
  }
  if (r.rt)
    out.push({ brand: 'rt', label: 'Rotten Tomatoes', href: r.rt.url || '',
               score: r.rt.score, sub: r.rt.avg ? r.rt.avg + '/10' : '' })
  return out
})
// cast thumbnails come either as a Plex path (/library/threads/…, which
// goes through our proxy with token) or already as a public URL from the
// Plex metadata CDN: the latter goes straight to the browser
const castThumb = (path) => {
  if (!path) return ''
  if (path.startsWith('http')) return path
  return imgUrl(fullDetail.value?.library_id ?? playCtx.target?.lib_id, path)
}
// duration: better the one the live session knows (server); playCtx only as fallback
const extDur = computed(() => extNow.value?.duration || playCtx.duration || 0)
// live position: the one from the last poll + what happened since then
// (only while playing; on pause it stays frozen). The 5 s poll is still the
// truth: this is painting, not accounting
const nowTick = ref(Date.now())
let tickT = null
onMounted(() => { tickT = setInterval(() => { nowTick.value = Date.now() }, 1000) })
onUnmounted(() => clearInterval(tickT))
const extPos = computed(() => {
  const n = extNow.value
  if (!n || n.position == null) return null
  // on pause or buffering the device doesn't advance: freeze here instead of
  // interpolating (otherwise the seek's re-buffers would run the bar ahead)
  if (n.paused || n.state === 'buffering') return n.position
  const extra = Math.max(0, (nowTick.value - (n._posTs || nowTick.value)) / 1000)
  const p = n.position + extra
  return extDur.value ? Math.min(p, extDur.value) : p
})
// live program progress: the guide's clock, not the stream's. Plugin live
// has no duration (the relay streams a rolling window), so with the airing's
// program_start/program_end — carried by the target and echoed by the relay
// through /api/play/now — the bar shows where the program really stands
// (elapsed/total + LIVE). Without them but with a DVR window, the bar is
// relative to the window (we sit dvr−start_back seconds into it). With
// neither: a static LIVE chip — never 0:00/0:00.
const liveProg = computed(() => {
  const src = isWeb.value ? (playCtx.target || {}) : (extNow.value || {})
  const ps = Number(src.program_start) || 0
  const pe = Number(src.program_end) || 0
  if (ps && pe > ps) {
    const total = pe - ps
    return { pos: Math.min(Math.max(0, nowTick.value / 1000 - ps), total),
             total, live: true }
  }
  const dvr = Number(isWeb.value ? playCtx.dvrSeconds
                                 : extNow.value?.dvr_seconds) || 0
  if (dvr > 0) {
    const back = Number(isWeb.value ? playCtx.startBack
                                    : extNow.value?.start_back) || 0
    return { pos: Math.max(0, dvr - back), total: dvr, live: false }
  }
  return null
})
// --- external seek (Show): the device can't jump, the server stops and
// relaunches with an offset. The local bar runs ahead to the target
// (optimistic) and the server corrects in the background; while dragging the
// thumb rules ===
const toast = (msg) => window.dispatchEvent(new CustomEvent('vass:toast', { detail: msg }))
const extSeekPos = ref(0)
const extDragging = ref(false)
watch(extPos, (p) => {
  if (!extDragging.value && p != null) extSeekPos.value = Math.round(p)
})
async function extSeekTo(pos) {
  const n = extNow.value
  if (!n || !n.supports_seek) return
  pos = Math.max(0, Math.round(pos))
  if (extDur.value) pos = Math.min(pos, extDur.value)
  extSeekPos.value = pos
  if (isWeb.value) seekTo(pos)   // with a group: the web tab travels too
  try {
    const r = await seekOn(n.id, pos)
    if (r?.downgraded) toast(t('play.seekDowngrade'))
    if (r?.errors?.length) toast(t('play.groupPartial', { errors: r.errors.join('; ') }))
  } catch (e) {
    toast(t('play.seekFailed', { error: e.message }))
    refreshNow()   // the optimism was a lie: back to the truth
  }
}
function onExtSeekEnd(v) {
  extDragging.value = false
  extSeekTo(Array.isArray(v) ? v[0] : v)
}
function extNudge(delta) {
  extSeekTo((extPos.value ?? 0) + delta)
}
// chips of the chosen audio/subs; if the subs were requested by track id
// (a number) there's no language to show: just the label
const trackChips = computed(() => {
  const out = []
  if (playCtx.audio) out.push(/^\d+$/.test(playCtx.audio)
    ? t('play.audioTrack')
    : `${t('play.audioTrack')} · ${playCtx.audio.toUpperCase()}`)
  if (playCtx.subs) {
    out.push(/^\d+$/.test(playCtx.subs)
      ? t('play.subTrack')
      : `${t('play.subTrack')} · ${playCtx.subs.toUpperCase()}`)
  }
  return out
})

const fmt = (s) => {
  s = Math.max(0, Math.floor(s || 0))
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60
  const mm = String(m).padStart(2, '0'), ss = String(sec).padStart(2, '0')
  return h ? `${h}:${mm}:${ss}` : `${m}:${ss}`
}
const viaLabel = computed(() => ({
  direct: t('play.viaDirect'), proxy: t('play.viaProxy'),
  file: t('play.viaFile'), darr: t('play.viaLive'), remux: t('play.viaRemux'),
}[webPlayer.via] || webPlayer.via))

let nudgeT = null
let nudgeTo = null   // target of the pending arrow nudge while we coalesce
function onSeekEnd(v) {
  dragging.value = false
  seekTo(Array.isArray(v) ? v[0] : v)
}
// v-slider does NOT emit 'change' in Vuetify 3 (only start/end/update) and
// with one-way binding the thumb bounces back on release: local v-model + @end.
// seekPos is local so the thumb doesn't jump while the proxy restarts the
// session; while dragging, sync must not stomp on it
const seekPos = ref(0)
const dragging = ref(false)
watch(() => [webPlayer.active, webPlayer.currentTime], ([a, t2]) => {
  if (a && !dragging.value && nudgeTo === null) seekPos.value = t2
})

// --- volume ---
const volPct = computed(() => {
  if (isWeb.value) return Math.round((webPlayer.muted ? 0 : webPlayer.volume) * 100)
  const v = extNow.value?.volume
  return v == null ? null : Math.round(v * 100)
})
const volIcon = computed(() => {
  const v = isWeb.value ? (webPlayer.muted ? 0 : webPlayer.volume) : extNow.value?.volume
  return !v ? 'mdi-volume-off' : 'mdi-volume-high'
})

// --- fullscreen: full viewport screen (in-app: the anchored popups must
// stay visible) and, if the browser allows it, real Fullscreen API on <html>.
// iOS doesn't allow document fullscreen: the in-app mode at 100vh stays,
// which is the most Safari offers ---
async function enterFs() {
  try { await document.documentElement.requestFullscreen({ navigationUI: 'hide' }) }
  catch { /* iOS and company: we stay in-app */ }
}
function exitFs() {
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {})
}
function toggleFs() {
  expanded.value = !expanded.value
  if (expanded.value) enterFs()
  else exitFs()
}
// manual exit from the top bar: if the phone is lying flat, ask it back to
// portrait first (owner, 2-ene: «le doy a la flecha para salir y, como sigo
// en landscape, se pone inmediatamente en pantalla completa»). The web can
// only lock the orientation while fullscreen: where the browser refuses
// (Firefox, auto-rotate off) the collapse simply sticks and the owner turns
// the phone by hand; either way the choice to re-maximize is theirs.
function collapseFs() {
  const so = screen.orientation
  if (touchDev && window.innerWidth > window.innerHeight && so?.lock) {
    let done = false
    const finish = () => {
      if (done) return
      done = true
      try { so.unlock() } catch { /* already free */ }
      expanded.value = false
      exitFs()
    }
    so.lock('portrait')
      .then(() => so.addEventListener('change', finish, { once: true }))
      .catch(finish)
    setTimeout(finish, 3500)   // the owner wants time to actually reach for the turn
    return
  }
  expanded.value = false
  exitFs()
}
// if the user leaves fullscreen their own way (ESC, browser gesture),
// we put back the expanded mode so it doesn't get out of sync
function onFsChange() {
  if (!document.fullscreenElement && expanded.value && isWeb.value) {
    expanded.value = false
  }
}
function onVideoClick() {
  if (!isWeb.value) return
  if (expanded.value) {
    // the tap that carried the swipe-up reveal must not pause the film
    if (swipeRevealed) { swipeRevealed = false; return }
    // on touch the controls no longer wake with a tap: they only answer to
    // the upward drag from the bottom (see onStageTouch), so a tap on the
    // dark screen simply does nothing
    if (touchDev && idle.value) return
    togglePlay()
    poke()
  } else toggleFs()
}

// --- touch: the controls only come back on a deliberate drag from the
// bottom of the screen upward (owner, 2-ene: «quiero que para que se
// muestren los controles, previamente se tenga que arrastrar de abajo a
// arriba»). The drag must START near the bottom edge and climb: whatever
// begins mid-screen is not the gesture, and a stray tap in the dark
// neither lights the controls nor pauses the film.
let swipeX = null
let swipeY = null
let swipeRevealed = false
function onStageTouch(e) {
  if (!touchDev || !expanded.value || !isWeb.value) return
  const t = e.touches[0]
  if (!t) return
  if (e.type === 'touchstart') {
    swipeX = t.clientX
    swipeY = t.clientY
    swipeRevealed = false
    return
  }
  if (swipeY === null || swipeRevealed) return
  if (swipeY < window.innerHeight * 0.65) { swipeY = null; return }
  const dy = swipeY - t.clientY
  if (dy > 60 && dy > Math.abs(t.clientX - swipeX)) {
    swipeRevealed = true
    poke()
  }
}
function onStageTouchEnd() { swipeY = null }

// --- mobile: turning the phone sideways maximizes the player, back to
// portrait folds it into the thumbnail (owner, 2-ene). No orientation lock:
// the device rotates free and the app follows it both ways. Some mobile
// browsers are slow firing the orientation media query (or don't fire it at
// all when the fullscreen API rotates the viewport): trust the viewport's own
// geometry, and listen to both signals, debounced through the rotation ---
let orientT = null
let lastLand = null
function onOrient() {
  clearTimeout(orientT)
  orientT = setTimeout(() => {
    if (!touchDev || !isWeb.value) return
    const land = window.innerWidth > window.innerHeight
    // only real rotations move the player: leaving the fullscreen also
    // resizes the viewport, and without this guard that same-orientation
    // resize re-maximized what the owner had just collapsed by hand
    if (land === lastLand) return
    lastLand = land
    if (land && !expanded.value) { expanded.value = true; enterFs() }
    else if (!land && expanded.value) { expanded.value = false; exitFs() }
  }, 150)
}
// whatever closes the web player (the X, the stop, the server) also
// closes the fullscreen: an expanded overlay over nothing would wait there
// for the next video to ambush its owner
watch(isWeb, (on) => {
  lastLand = window.innerWidth > window.innerHeight
  if (!on && expanded.value) { expanded.value = false; exitFs() }
})

// in fullscreen the controls hide themselves after a few seconds — on touch
// too: the strip used to stay nailed to the screen forever (owner, 2-ene:
// «se ve SIEMPRE una franja que no desaparece»); a tap on the video wakes them
const touchDev = window.matchMedia('(hover: none)').matches
const idle = ref(false)
let idleT = null
function poke() {
  idle.value = false
  clearTimeout(idleT)
  if (expanded.value && webPlayer.playing)
    idleT = setTimeout(() => { idle.value = true }, touchDev ? 3500 : 3000)
}
watch([expanded, () => webPlayer.playing], poke)

// ±n seconds with the arrows' own coalescing: each seek on the proxy destroys
// and relaunches the transcode session, so fast presses (or taps on the skip
// buttons) fold into a single relaunch
function nudgeSecs(d) {
  if (!webPlayer.seekable) return
  // base = target of the pending nudge (if any): during coalescing
  // currentTime keeps ticking and the sync watch would stomp seekPos between
  // presses, so 4 fast presses would add up on the same point
  const base = nudgeTo ?? (seekPos.value || webPlayer.currentTime)
  const to = Math.min(Math.max(0, base + d), webPlayer.duration || 1e9)
  nudgeTo = to
  seekPos.value = to   // move the thumb right away: the proxy's seek takes a while to answer
  clearTimeout(nudgeT)
  nudgeT = setTimeout(() => { nudgeTo = null; seekTo(seekPos.value) }, 450)
  poke()
}

function onKey(e) {
  if (!active.value) return
  const tag = e.target.tagName
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) return
  // if focus is on a slider, its native arrows already adjust it (and on the
  // progress one they fire @end → seek); don't duplicate the action
  if (e.target.closest?.('.v-slider')) return
  if (e.key === ' ' && isWeb.value) { e.preventDefault(); togglePlay() }
  else if (e.key === 'f' || e.key === 'F') { e.preventDefault(); toggleFs() }
  else if (e.key === 'Escape') expanded.value = false
  // arrows: ±10 s forward/back and ±5% volume (Web player only)
  else if (isWeb.value && ['ArrowLeft', 'ArrowRight'].includes(e.key)) {
    if (!webPlayer.seekable) return
    e.preventDefault()
    nudgeSecs(e.key === 'ArrowRight' ? 10 : -10)
  } else if (isWeb.value && ['ArrowUp', 'ArrowDown'].includes(e.key)) {
    e.preventDefault()
    const v = (webPlayer.muted ? 0 : webPlayer.volume) + (e.key === 'ArrowUp' ? 0.05 : -0.05)
    setVolume(Math.min(1, Math.max(0, v)))
    poke()
  }
}
onMounted(() => {
  window.addEventListener('keydown', onKey)
  document.addEventListener('fullscreenchange', onFsChange)
  window.addEventListener('orientationchange', onOrient)
  window.addEventListener('resize', onOrient)
})
onUnmounted(() => {
  window.removeEventListener('keydown', onKey)
  document.removeEventListener('fullscreenchange', onFsChange)
  window.removeEventListener('orientationchange', onOrient)
  window.removeEventListener('resize', onOrient)
  clearTimeout(orientT)
})
onUnmounted(() => {
  window.removeEventListener('keydown', onKey)
  clearTimeout(idleT)
  clearTimeout(nudgeT)
})
</script>

<template>
  <!-- Teleport outside v-main: the in-app fullscreen and the popups are always
       relative to the viewport, without the shell's stacking contexts -->
  <Teleport to="body">
    <!-- web video stage: big preview floating over the bar that, when
         expanded, takes the whole screen (the expanded bar's controls overlay
         it with selective pointer-events) -->
    <div v-show="isWeb" class="wp-stage" :class="{ 'stage-fs': expanded && isWeb }"
         :style="stageStyle" @click="onVideoClick"
         @touchstart.passive="onStageTouch" @touchmove.passive="onStageTouch"
         @touchend.passive="onStageTouchEnd" @touchcancel.passive="onStageTouchEnd">
      <video ref="videoEl" class="wp-video" playsinline />
    </div>

    <div class="wp-bar" :class="{ 'wp-expanded': expanded && isWeb, 'wp-idle-mini': !active && !wpOrder }"
         @mousemove="expanded && isWeb && poke()">
      <!-- the mini-player's background is the blurred fanart with a gradient -->
      <template v-if="leftArt && !(expanded && isWeb)">
        <div class="wp-bg" :style="{ backgroundImage: `url(${leftArt})` }" />
        <div class="wp-bg-grad" />
      </template>

      <template v-if="!(expanded && isWeb)">
        <div class="wp-meta" :title="active ? t('play.expand') : ''"
             @click="active && toggleFs()">
          <img v-if="(active || wpOrder) && leftArt" class="wp-fanart" :src="leftArt" :alt="shownTitle">
          <div v-else class="wp-fanart wp-idle-art">
            <v-icon size="24">mdi-filmstrip-off</v-icon>
          </div>
          <div class="wp-names">
            <div class="wp-title text-truncate"
                 :class="{ 'wp-idle-text': !active && !wpOrder }">
              {{ (active || wpOrder) ? shownTitle : t('play.nothingPlaying') }}
            </div>
            <div v-if="active || wpOrder" class="wp-sub">
              <span v-if="isWeb" class="wp-chip">{{ viaLabel }}</span>
              <span v-if="isWeb && webPlayer.drm" class="wp-chip" title="Widevine">DRM</span>
              <span v-if="!isWeb && wpOrder && wpStateLabel" class="wp-chip">{{ wpStateLabel }}</span>
              <span v-else-if="!isWeb" class="wp-chip wp-player">{{ shownSub }}</span>
              <span v-if="isWeb && webPlayer.error" class="wp-err">
                {{ webPlayer.error === 'drm-cdm' ? t('play.drmNoCdm') : t('play.playError') }}
              </span>
              <span v-else-if="playCtx.subtitle" class="wp-sec text-truncate">
                {{ playCtx.subtitle }}
              </span>
            </div>
          </div>
        </div>

        <div ref="centerEl" class="wp-center">
          <div class="wp-btns">
            <!-- previous/next track/chapter: for now without a queue context
                 (later with episode navigation) -->
            <button class="wp-ctl" disabled :title="t('play.soon')">
              <v-icon size="22">mdi-skip-previous</v-icon>
            </button>
            <button class="wp-big" :disabled="!active"
                    :title="bigTitle" @click="bigBtn">
              <v-icon size="26">{{ bigIcon }}</v-icon>
            </button>
            <button class="wp-stop" :disabled="!active && !wpOrder"
                    :title="t('play.stop')" @click="stopAll()">
              <v-icon size="15">mdi-stop</v-icon>
            </button>
            <button class="wp-ctl" disabled :title="t('play.soon')">
              <v-icon size="22">mdi-skip-next</v-icon>
            </button>
          </div>
          <!-- the progress row is ALWAYS rendered (with an empty marker) and
               has a fixed height: that way the buttons don't dance between states -->
          <div class="wp-progress">
            <template v-if="isWeb && webPlayer.seekable">
              <span class="wp-time">{{ fmt(webPlayer.currentTime) }}</span>
              <!-- @end (not update): on proxy each seek restarts the transcode
                   session, firing it during the drag would be madness -->
              <v-slider hide-details class="wp-seek" color="primary" :min="0" :max="webPlayer.duration" :step="1"
                        v-model="seekPos" @start="dragging = true" @end="onSeekEnd" />
              <span class="wp-time">{{ fmt(webPlayer.duration) }}</span>
            </template>
            <template v-else-if="isWeb && webPlayer.duration">
              <span class="wp-time">{{ fmt(webPlayer.currentTime) }}</span>
              <v-slider hide-details class="wp-seek" :min="0" :max="webPlayer.duration" :step="1"
                        :model-value="webPlayer.currentTime" color="grey" disabled />
              <span class="wp-time">{{ fmt(webPlayer.duration) }}</span>
            </template>
            <template v-else-if="liveProg">
              <!-- live: the program's own clock (or the DVR window), never 0:00 -->
              <span class="wp-time">{{ fmt(liveProg.pos) }}</span>
              <v-slider hide-details class="wp-seek" :model-value="liveProg.pos"
                        :max="liveProg.total" disabled color="grey" />
              <span class="wp-time">{{ fmt(liveProg.total) }}</span>
              <span v-if="liveProg.live" class="wp-live-chip">{{ t('play.live') }}</span>
            </template>
            <template v-else-if="isWeb">
              <span class="wp-live-chip">{{ webPlayer.via === 'darr' ? t('play.live') : t('play.noSeek') }}</span>
            </template>
            <template v-else-if="extNow && extDur && extPos != null && extNow.supports_seek">
              <span class="wp-time" :title="t('play.estimated')">{{ fmt(extSeekPos) }}</span>
              <button class="wp-nudge" :title="t('play.seekBack')" @click="extNudge(-30)">
                <v-icon size="17">mdi-rewind</v-icon>
              </button>
              <!-- like on Web: only on release; each seek relaunches the device -->
              <v-slider hide-details class="wp-seek" color="primary" :min="0" :max="extDur" :step="1"
                        v-model="extSeekPos" @start="extDragging = true" @end="onExtSeekEnd" />
              <button class="wp-nudge" :title="t('play.seekFwd')" @click="extNudge(30)">
                <v-icon size="17">mdi-fast-forward</v-icon>
              </button>
              <span class="wp-time">{{ fmt(extDur) }}</span>
            </template>
            <template v-else-if="extNow && extDur && extPos != null">
              <span class="wp-time" :title="t('play.estimated')">{{ fmt(extPos) }}</span>
              <v-slider hide-details class="wp-seek" :model-value="extPos"
                        :max="extDur" disabled color="grey" />
              <span class="wp-time">{{ fmt(extDur) }}</span>
            </template>
            <template v-else-if="active">
              <!-- live with no clock to show: a bare LIVE, not a fake 0:00 -->
              <span class="wp-live-chip">{{ t('play.live') }}</span>
            </template>
            <template v-else>
              <span class="wp-time">0:00</span>
              <v-slider hide-details class="wp-seek" :model-value="0" :max="100" disabled />
              <span class="wp-time">0:00</span>
            </template>
          </div>
        </div>

        <div class="wp-right">
          <!-- tracks of the plugin stream (audio/subs + from the beginning):
               only when the relay announced tracks for what's playing -->
          <v-menu v-if="trackInfo" v-model="trackD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-side wp-side-tracks" v-bind="mp" :title="t('play.tracks')">
                <v-icon size="21">mdi-subtitles-outline</v-icon>
                <span class="wp-side-label">{{ t('play.tracks') }}</span>
              </button>
            </template>
            <TracksPopup :info="trackInfo" :local="drmTrackCtl" />
          </v-menu>
          <v-menu v-model="volD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-side" v-bind="mp" :title="t('play.volume')">
                <v-icon size="21">{{ volIcon }}</v-icon>
                <span class="wp-side-label">{{ volPct === null ? '—' : volPct + '%' }}</span>
              </button>
            </template>
            <VolumePopup :members="volMembers" :player-name="activePlayer?.name" />
          </v-menu>
          <!-- grouping: like on MA, an icon with a counter between volume and player -->
          <v-menu v-model="groupD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-side wp-side-group" v-bind="mp" :title="t('play.groupMembers')">
                <v-badge :content="groupCount" color="#4a4a4a" :model-value="true"
                         offset-top="-3" offset-end="-4">
                  <v-icon size="21" :color="groupCount > 1 ? 'primary' : undefined">
                    mdi-account-group-outline
                  </v-icon>
                </v-badge>
                <span class="wp-side-label" :class="{ 'text-primary': groupCount > 1 }">
                  {{ t('play.nPlayers', groupCount) }}
                </span>
              </button>
            </template>
            <GroupPopup :primary="activePlayer" @close="groupD = false" />
          </v-menu>
          <v-menu v-model="playD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-side" v-bind="mp" :title="t('play.playersTitle')">
                <v-icon size="21">{{ playerIcon(activePlayer || { kind: 'browser' }) }}</v-icon>
                <span class="wp-side-label text-truncate">{{ activePlayer?.name }}</span>
              </button>
            </template>
            <PlayersPopup @close="playD = false" />
          </v-menu>
        </div>
      </template>

      <!-- fullscreen overlay (Web) -->
      <template v-if="expanded && isWeb">
        <div class="wp-fs-top" :class="{ 'fs-hidden': idle }">
          <v-btn icon variant="text" :title="t('play.collapse')" @click="collapseFs">
            <v-icon size="26">mdi-chevron-down</v-icon>
          </v-btn>
          <div class="wp-fs-title text-truncate">{{ shownTitle }}</div>
          <v-btn icon variant="text" :title="t('play.close')" @click="stopAll()">
            <v-icon size="24">mdi-close</v-icon>
          </v-btn>
        </div>
        <div class="wp-fs-ctrls" :class="{ 'fs-hidden': idle }">
          <div v-if="webPlayer.seekable" class="wp-fs-row">
            <span class="wp-time">{{ fmt(webPlayer.currentTime) }}</span>
            <v-slider hide-details class="wp-seek" color="primary" :min="0" :max="webPlayer.duration" :step="1"
                      :thumb-size="touchDev ? 26 : 14" :track-size="touchDev ? 6 : 4"
                      v-model="seekPos" @start="dragging = true" @end="onSeekEnd" />
            <span class="wp-time">{{ fmt(webPlayer.duration) }}</span>
          </div>
          <div v-else-if="liveProg" class="wp-fs-row">
            <span class="wp-time">{{ fmt(liveProg.pos) }}</span>
            <v-slider hide-details class="wp-seek" :model-value="liveProg.pos"
                      :max="liveProg.total" disabled color="grey" />
            <span class="wp-time">{{ fmt(liveProg.total) }}</span>
            <span v-if="liveProg.live" class="wp-live-chip">{{ t('play.live') }}</span>
          </div>
          <div v-else-if="webPlayer.duration" class="wp-fs-row">
            <!-- not seekable through the proxy, but the clock still rides:
                 a fullscreen without any progress bar reads as broken -->
            <span class="wp-time">{{ fmt(webPlayer.currentTime) }}</span>
            <v-slider hide-details class="wp-seek" :min="0" :max="webPlayer.duration"
                      :model-value="webPlayer.currentTime" disabled color="grey" />
            <span class="wp-time">{{ fmt(webPlayer.duration) }}</span>
          </div>
          <div v-else class="wp-fs-row">
            <span class="wp-live-chip">{{ webPlayer.via === 'darr' ? t('play.live') : t('play.noSeek') }}</span>
          </div>
          <!-- one row, YouTube-style: transport left, chips right. Stacking
               three centered rows ate the phone's landscape height and left
               the slider stranded mid-screen (owner's photo, 2-ene) -->
          <div class="wp-fs-row wp-fs-main">
            <button class="wp-ctl" :disabled="!webPlayer.seekable"
                    :title="t('play.seekBack')" @click="nudgeSecs(-30)">
              <v-icon :size="touchDev ? 34 : 26">mdi-rewind</v-icon>
            </button>
            <button class="wp-big" :title="bigTitle" @click="bigBtn">
              <v-icon :size="touchDev ? 40 : 30">{{ bigIcon }}</v-icon>
            </button>
            <button class="wp-ctl" :disabled="!webPlayer.seekable"
                    :title="t('play.seekFwd')" @click="nudgeSecs(30)">
              <v-icon :size="touchDev ? 34 : 26">mdi-fast-forward</v-icon>
            </button>
            <v-spacer />
            <v-menu v-model="fsVolD" location="top" offset="16" scrim
                    content-class="vass-blur-content" :close-on-content-click="false">
              <template #activator="{ props: mp }">
                <button class="wp-devchip" v-bind="mp" :title="t('play.volume')">
                  <v-icon size="17">{{ volIcon }}</v-icon> {{ volPct ?? '—' }}
                </button>
              </template>
              <VolumePopup :members="volMembers" :player-name="activePlayer?.name" />
            </v-menu>
            <!-- with a group the chip opens volume (devices + group);
                 without a group, the selector to move the video to another screen -->
            <v-menu v-model="fsPlayD" location="top" offset="16" scrim
                    content-class="vass-blur-content" :close-on-content-click="false">
              <template #activator="{ props: mp }">
                <button class="wp-devchip" v-bind="mp">
                  <v-icon size="17">mdi-web</v-icon> {{ activePlayer?.name }}
                </button>
              </template>
              <VolumePopup v-if="groupCount > 1" :members="volMembers"
                           :player-name="activePlayer?.name" />
              <PlayersPopup v-else @close="fsPlayD = false" />
            </v-menu>
            <v-menu v-if="trackInfo" v-model="fsTrackD" location="top" offset="16" scrim
                    content-class="vass-blur-content" :close-on-content-click="false">
              <template #activator="{ props: mp }">
                <button class="wp-devchip" v-bind="mp" :title="t('play.tracks')">
                  <v-icon size="17">mdi-subtitles-outline</v-icon> {{ t('play.tracks') }}
                </button>
              </template>
              <TracksPopup :info="trackInfo" :local="drmTrackCtl" />
            </v-menu>
          </div>
        </div>
      </template>
    </div>

    <!-- fullscreen for external players: 'now playing' -->
    <div v-if="expanded && !isWeb && active" class="wp-full">
      <div v-if="leftArt" class="wp-full-bg" :style="{ backgroundImage: `url(${leftArt})` }" />
      <div class="wp-fs-exit">
        <v-btn icon variant="text" :title="t('play.collapse')" @click="toggleFs">
          <v-icon size="26">mdi-chevron-down</v-icon>
        </v-btn>
      </div>
      <div class="wp-full-body">
        <!-- Plex: full detail (big poster + synopsis) MA-style -->
        <div v-if="fullDetail" class="wp-ficha">
          <img v-if="fichaPoster" class="wp-ficha-poster" :src="fichaPoster" :alt="fichaTitle">
          <div class="wp-ficha-info">
            <div class="wp-ficha-title">{{ fichaTitle }}</div>
            <div v-if="fichaEp" class="wp-ficha-ep">{{ fichaEp }}</div>
            <div v-if="fichaMeta.length" class="wp-ficha-meta">
              <span v-for="(m, i) in fichaMeta" :key="i">{{ m }}</span>
              <span v-if="fullDetail.rating" class="wp-ficha-star">★ {{ Number(fullDetail.rating).toFixed(1) }}</span>
            </div>
            <div v-if="fullDetail.tagline" class="wp-ficha-tagline">{{ fullDetail.tagline }}</div>
            <p v-if="fullDetail.summary" class="wp-ficha-summary">{{ fullDetail.summary }}</p>
            <div v-if="playCtx.subtitle && !fullDetail.summary" class="wp-ficha-sub">{{ playCtx.subtitle }}</div>
            <div v-if="trackChips.length" class="wp-ficha-tracks">
              <span v-for="c in trackChips" :key="c" class="wp-ficha-chip">{{ c }}</span>
            </div>
            <div v-if="fichaChips.length" class="wp-ficha-links">
              <a v-for="c in fichaChips" :key="c.label" class="rating-chip"
                 :href="c.href || undefined" target="_blank" rel="noopener"
                 :title="c.label">
                <BrandIcon :brand="c.brand" :size="15" />
                <b>{{ c.score }}</b>
                <span v-if="c.sub" class="rating-sub">{{ c.sub }}</span>
              </a>
            </div>
            <div v-if="(fullDetail.cast || []).length" class="wp-ficha-cast">
              <div v-for="c in fullDetail.cast.slice(0, 8)" :key="c.name" class="wp-cast">
                <img v-if="c.thumb" :src="castThumb(c.thumb)" :alt="c.name">
                <div v-else class="wp-cast wp-cast-empty"><v-icon size="16">mdi-account</v-icon></div>
                <span class="wp-cast-name">{{ c.name }}</span>
              </div>
            </div>
          </div>
        </div>
        <!-- files/TV: no detail, slightly bigger centered poster -->
        <template v-else>
          <img v-if="playCtx.thumb" class="wp-full-art" :src="playCtx.thumb" :alt="shownTitle">
          <div class="wp-full-title text-truncate">{{ shownTitle }}</div>
          <div class="wp-full-sub text-truncate">{{ [playCtx.subtitle, shownSub].filter(Boolean).join(' · ') }}</div>
        </template>
      </div>
      <div class="wp-fs-ctrls">
        <div v-if="extNow && extDur && extPos != null && extNow.supports_seek" class="wp-fs-row">
          <span class="wp-time" :title="t('play.estimated')">{{ fmt(extSeekPos) }}</span>
          <button class="wp-nudge" :title="t('play.seekBack')" @click="extNudge(-30)">
            <v-icon size="20">mdi-rewind</v-icon>
          </button>
          <v-slider hide-details class="wp-seek" color="primary" :min="0" :max="extDur" :step="1"
                    v-model="extSeekPos" @start="extDragging = true" @end="onExtSeekEnd" />
          <button class="wp-nudge" :title="t('play.seekFwd')" @click="extNudge(30)">
            <v-icon size="20">mdi-fast-forward</v-icon>
          </button>
          <span class="wp-time">{{ fmt(extDur) }}</span>
        </div>
        <div v-else-if="extNow && extDur && extPos != null" class="wp-fs-row">
          <span class="wp-time" :title="t('play.estimated')">{{ fmt(extPos) }}</span>
          <v-slider hide-details class="wp-seek" :model-value="extPos"
                    :max="extDur" disabled color="grey" />
          <span class="wp-time">{{ fmt(extDur) }}</span>
        </div>
        <div v-else-if="liveProg" class="wp-fs-row">
          <span class="wp-time">{{ fmt(liveProg.pos) }}</span>
          <v-slider hide-details class="wp-seek" :model-value="liveProg.pos"
                    :max="liveProg.total" disabled color="grey" />
          <span class="wp-time">{{ fmt(liveProg.total) }}</span>
          <span v-if="liveProg.live" class="wp-live-chip">{{ t('play.live') }}</span>
        </div>
        <div class="wp-fs-row wp-fs-center">
          <button class="wp-big" :title="bigTitle" @click="bigBtn">
            <v-icon size="30">{{ bigIcon }}</v-icon>
          </button>
          <button class="wp-stop" :title="t('play.stop')" @click="stopAll()">
            <v-icon size="16">mdi-stop</v-icon>
          </button>
        </div>
        <div class="wp-fs-row wp-fs-center">
          <v-menu v-model="extGroupD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-devchip" v-bind="mp" :title="t('play.groupMembers')">
                <v-icon size="15" :color="groupCount > 1 ? 'primary' : undefined">
                  mdi-account-group-outline
                </v-icon>
                <span>{{ groupCount }}</span>
              </button>
            </template>
            <GroupPopup :primary="activePlayer" @close="extGroupD = false" />
          </v-menu>
          <!-- with a group the chip opens volume (devices + group);
               without a group, the selector to move the video to another screen -->
          <v-menu v-model="extPlayD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-devchip" v-bind="mp">
                <v-icon size="15">{{ playerIcon(activePlayer) }}</v-icon> {{ activePlayer?.name }}
              </button>
            </template>
            <VolumePopup v-if="groupCount > 1" :members="volMembers"
                         :player-name="activePlayer?.name" />
            <PlayersPopup v-else @close="extPlayD = false" />
          </v-menu>
          <v-menu v-if="trackInfo" v-model="extTrackD" location="top" offset="16" scrim
                  content-class="vass-blur-content" :close-on-content-click="false">
            <template #activator="{ props: mp }">
              <button class="wp-devchip" v-bind="mp" :title="t('play.tracks')">
                <v-icon size="15">mdi-subtitles-outline</v-icon> {{ t('play.tracks') }}
              </button>
            </template>
            <TracksPopup :info="trackInfo" :local="drmTrackCtl" />
          </v-menu>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
/* Collapsed: 72px MA-style bar (fanart+meta | controls+progress | vol+player) */
.wp-bar {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 0 16px;
  height: 80px;
  background: #141414;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  /* above Vuetify's drawer (1520): the bar crosses the full width;
     below the popups (2000+) so the anchored menus are visible */
  z-index: 1600;
  overflow: hidden;
}
/* Expanded (Web): the bar becomes a transparent overlay of controls;
   the video is painted by the fullscreen stage underneath */
.wp-expanded {
  height: 100vh;
  height: 100dvh;   /* mobile browsers' dynamic toolbars: no phantom strip */
  padding: 0;
  background: transparent;
  border-top: none;
  z-index: 1700;
  display: block;
  pointer-events: none;   /* let clicks through to the video… */
}
.wp-expanded .wp-fs-top,
.wp-expanded .wp-fs-ctrls { pointer-events: auto; }   /* …except the controls */
/* big preview of the web video floating over the bar, centered */
.wp-stage {
  position: fixed;
  left: 50%;
  transform: translateX(-50%);
  bottom: 80px;
  width: min(720px, 56vw);
  aspect-ratio: 16 / 9;
  border-radius: 12px 12px 0 0;
  overflow: hidden;
  background: #000;
  box-shadow: 0 -10px 44px rgba(0, 0, 0, 0.65), 0 0 0 1px rgba(255, 255, 255, 0.07);
  cursor: pointer;
  z-index: 1595;
}
.stage-fs {
  inset: 0;
  left: 0;
  transform: none;
  width: 100%;
  aspect-ratio: auto;
  border-radius: 0;
  box-shadow: none;
  cursor: default;
  z-index: 1690;
}
.wp-video {
  width: 100%;
  height: 100%;
  display: block;
  background: #000;
  object-fit: contain;
}
/* blurred fanart as the mini-player's background, fading to black on the right */
.wp-bg {
  position: absolute;
  inset: -12px;
  background-size: cover;
  background-position: center 35%;
  filter: blur(16px) brightness(0.5) saturate(1.15);
}
.wp-bg-grad {
  position: absolute;
  inset: 0;
  background: linear-gradient(90deg, rgba(16, 16, 16, 0.35), rgba(16, 16, 16, 0.82) 45%, rgba(14, 14, 14, 0.96));
}
.wp-meta, .wp-center, .wp-right { position: relative; z-index: 1; }
.wp-meta { display: flex; align-items: center; gap: 12px; min-width: 0; max-width: 30vw; cursor: pointer; }
.wp-fanart {
  width: 104px;
  height: 58px;
  flex: none;
  object-fit: cover;
  border-radius: 6px;
  background: #000;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.55);
}
.wp-idle-art {
  display: flex;
  align-items: center;
  justify-content: center;
  color: #5a5a5a;
  background: rgba(255, 255, 255, 0.04);
  box-shadow: none;
}
.wp-idle-text { color: #8a8a8a; }
.wp-names { min-width: 0; }
.wp-title { font-size: 13.5px; }
.wp-sub { display: flex; gap: 8px; align-items: center; font-size: 11.5px; }
.wp-sec { color: #c4c4c4; min-width: 0; }
.wp-chip {
  font-size: 10.5px;
  text-transform: uppercase;
  letter-spacing: 0.4px;
  color: #9ecbff;
  border: 1px solid rgba(158, 203, 255, 0.35);
  border-radius: 4px;
  padding: 1px 6px;
}
.wp-player { color: #8fd19e; border-color: rgba(143, 209, 158, 0.35); }
.wp-err { color: #e57373; }
/* center: buttons on top, progress below (like MA). Centered on the SCREEN
   (not on the remaining space), same as the fullscreen controls */
.wp-center {
  position: absolute;
  left: 50%;
  transform: translateX(-50%);
  width: min(680px, 52vw);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 0;
  min-width: 0;
}
.wp-btns { display: flex; align-items: center; gap: 22px; }
.wp-progress { display: flex; align-items: center; gap: 10px; width: 100%; max-width: 640px; height: 30px; }
.wp-progress:has(.wp-live-chip) { justify-content: center; }
.wp-seek { flex: 1; }
/* Vuetify's slider brings min-height 32 + extra padding: compact it so
   buttons+progress fit in the 80px bar without being clipped */
.wp-progress :deep(.v-input--slider),
.wp-fs-row :deep(.v-input--slider) { height: 26px; min-height: 26px; }
.wp-progress :deep(.v-input__control),
.wp-fs-row :deep(.v-input__control) { min-height: 26px; }
.wp-time { font-size: 11.5px; color: #a0a0a0; white-space: nowrap; min-width: 38px; text-align: center; }
.wp-live-chip {
  font-size: 10.5px;
  color: #ff8a80;
  border: 1px solid rgba(255, 138, 128, 0.4);
  border-radius: 4px;
  padding: 1px 8px;
  letter-spacing: 1px;
}

/* big round light play button with a dark icon (MA image) */
.wp-big {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  border: none;
  background: #e8e8e8;
  color: #101010;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background-color 0.15s;
}
.wp-big:hover:not(:disabled) { background: #fff; }
.wp-big:disabled { opacity: 0.35; cursor: default; }
/* stop: round but outlined, smaller than the play */
.wp-stop {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 1.5px solid rgba(255, 255, 255, 0.45);
  background: transparent;
  color: #e0e0e0;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: border-color 0.15s, background-color 0.15s;
}
.wp-stop:hover:not(:disabled) { border-color: #fff; background: rgba(255, 255, 255, 0.08); }
.wp-stop:disabled { opacity: 0.3; cursor: default; }
.wp-ctl {
  background: none;
  border: none;
  color: #e0e0e0;
  cursor: pointer;
  display: flex;
  padding: 6px;
  border-radius: 50%;
}
/* ±30 s next to the external seek bar: more discreet than the skips */
.wp-nudge {
  background: none;
  border: none;
  color: #bdbdbd;
  cursor: pointer;
  display: flex;
  align-items: center;
  padding: 2px;
  border-radius: 50%;
}
.wp-nudge:hover { color: #fff; background: rgba(255, 255, 255, 0.08); }
.wp-ctl:hover:not(:disabled) { background: rgba(255, 255, 255, 0.1); }
.wp-ctl:disabled { color: #5a5a5a; cursor: default; }

/* right: icon + mini-label below (70% / room name). margin-left auto because
   the center is now absolute and no longer pushes from the flex flow */
.wp-right { display: flex; align-items: center; gap: 4px; margin-left: auto; }
.wp-side {
  background: none;
  border: none;
  color: #e0e0e0;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 6px 10px;
  border-radius: 8px;
  max-width: 96px;
}
.wp-side:hover { background: rgba(255, 255, 255, 0.08); }
.wp-side-label {
  font-size: 10px;
  color: #a0a0a0;
  max-width: 84px;
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* --- fullscreen overlay --- */
.wp-fs-exit { position: absolute; top: 10px; left: 10px; z-index: 2; }
/* the web fullscreen's top bar: collapse, title, close. Fixed to the
   viewport, not absolute to the bar: whatever the cascade does to the bar's
   height, these two stay at the screen's edges */
.wp-fs-top {
  position: fixed;
  top: 8px;
  left: 8px;
  right: 8px;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 4px;
  transition: opacity 0.35s;
}
.wp-fs-title {
  flex: 1;
  min-width: 0;
  font-size: 14px;
  color: #eee;
  text-shadow: 0 1px 4px rgba(0, 0, 0, 0.9);
}
.wp-fs-ctrls {
  position: fixed;   /* same as .wp-fs-top: anchored to the screen itself */
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 2;
  padding: 60px 40px 20px;
  background: linear-gradient(to top, rgba(0, 0, 0, 0.8), rgba(0, 0, 0, 0.35) 55%, transparent);
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition: opacity 0.35s;
}
.fs-hidden { opacity: 0; pointer-events: none; }
/* the sleep must be deaf as well as blind: `.wp-expanded .wp-fs-ctrls`
   declares pointer-events:auto and OUTCLASSES `.fs-hidden`, so the hidden
   controls used to stay invisible-but-touchable — a tap down there seeked
   on the ghost slider and woke the bar with its mousemove (owner, 2-ene:
   «el tap, si cae en la barra de progreso, salta el seek hasta donde le
   has dado»). Same selector, same specificity war, won */
.wp-expanded .wp-fs-top.fs-hidden,
.wp-expanded .wp-fs-ctrls.fs-hidden { pointer-events: none; }
.wp-fs-row { display: flex; align-items: center; gap: 16px; }
.wp-fs-center { justify-content: center; gap: 34px; }
/* the web fullscreen's single control row: transport left, chips right */
.wp-fs-main { gap: 18px; }
.wp-devchip {
  background: rgba(255, 255, 255, 0.12);
  border: none;
  color: #fff;
  border-radius: 8px;
  padding: 5px 12px;
  font-size: 12.5px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}
.wp-devchip:hover { background: rgba(255, 255, 255, 0.2); }

/* --- external now playing, fullscreen --- */
.wp-full {
  position: fixed;
  inset: 0;
  z-index: 1700;
  background: #101010;
  display: flex;
  flex-direction: column;
}
.wp-full-bg {
  position: absolute;
  inset: -60px;
  background-size: cover;
  background-position: center;
  filter: blur(70px) brightness(0.45);
  transform: scale(1.15);
}
.wp-full-body {
  position: relative;
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding: 40px;
  min-width: 0;
}
.wp-full-art {
  width: min(420px, 55vw);
  aspect-ratio: 1;
  object-fit: cover;
  border-radius: 12px;
  box-shadow: 0 12px 48px rgba(0, 0, 0, 0.6);
}
.wp-full-title { font-size: 24px; font-weight: 600; max-width: 80vw; }
.wp-full-sub { font-size: 15px; color: #b8b8b8; max-width: 80vw; }

/* external 'now playing' detail: tall poster + info on the left (MA-style) */
.wp-ficha {
  display: flex;
  align-items: center;
  gap: 44px;
  max-width: 1080px;
  padding: 0 40px;
}
.wp-ficha-poster {
  height: min(68vh, 560px);
  aspect-ratio: 2 / 3;
  object-fit: cover;
  border-radius: 14px;
  box-shadow: 0 18px 64px rgba(0, 0, 0, 0.7);
  flex: none;
}
.wp-ficha-info {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
  max-width: 560px;
  max-height: 82vh;
  overflow-y: auto;
  text-align: left;
  padding-right: 6px;
}
.wp-ficha-title { font-size: 30px; font-weight: 700; line-height: 1.15; }
.wp-ficha-ep { font-size: 16px; color: #cfcfcf; }
.wp-ficha-meta { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; font-size: 14px; color: #b0b0b0; }
.wp-ficha-meta > span + span::before { content: '·'; margin-right: 10px; color: #6a6a6a; }
.wp-ficha-star { color: #ffd54f; }
.wp-ficha-tagline { font-style: italic; color: #cfcfcf; font-size: 14.5px; }
.wp-ficha-summary {
  margin: 0;
  font-size: 14.5px;
  line-height: 1.55;
  color: #c4c4c4;
  max-height: 34vh;
  overflow-y: auto;
  padding-right: 6px;
}
.wp-ficha-sub { font-size: 13px; color: #8a8a8a; }
.wp-ficha-tracks { display: flex; gap: 8px; flex-wrap: wrap; }
.wp-ficha-chip {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.5px;
  color: #9ecbff;
  border: 1px solid rgba(158, 203, 255, 0.35);
  border-radius: 4px;
  padding: 2px 8px;
}
.wp-ficha-links { display: flex; gap: 12px; flex-wrap: wrap; }
.rating-chip {
  display: inline-flex; align-items: center; gap: 6px;
  background: rgba(0, 0, 0, 0.45); border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 8px; padding: 4px 10px; font-size: 13px;
  color: inherit; text-decoration: none;
}
a.rating-chip:hover { border-color: #03a9f4; color: #fff; }
.rating-chip b { font-size: 14px; }
.rating-sub { color: #a0a0a0; font-size: 11.5px; }
.wp-ficha-link {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: #cfcfcf;
  font-size: 13px;
  text-decoration: none;
  border: 1px solid rgba(255, 255, 255, 0.2);
  border-radius: 6px;
  padding: 4px 10px;
}
.wp-ficha-link:hover { background: rgba(255, 255, 255, 0.08); color: #fff; }
.wp-ficha-cast { display: flex; gap: 14px; flex-wrap: wrap; margin-top: 2px; }
.wp-cast {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  width: 58px;
}
.wp-cast img, .wp-cast-empty {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  object-fit: cover;
  background: rgba(255, 255, 255, 0.08);
  display: flex;
  align-items: center;
  justify-content: center;
  color: #777;
}
.wp-cast-name {
  font-size: 10px;
  color: #9a9a9a;
  text-align: center;
  line-height: 1.2;
  max-height: 24px;
  overflow: hidden;
}

/* ── mobile: compact mini-player — no fanart nor side labels, the progress
   bar rules and the controls shrink to icons ── */
@media (max-width: 959px) {
  /* :not(.wp-expanded) because this block sits later in the cascade than
     .wp-expanded and shares its specificity: the mini-bar's 64px was
     crushing the fullscreen overlay into a strip at the bottom — the owner's
     photos (2-ene): «top bar» at the feet and the chips piled mid-screen */
  /* the bottomnav is gone (owner, 2-ene): the mini-bar sits at the very
     bottom. The safe area is paid INSIDE the bar (extra height + padding),
     never as a bottom offset: lifting the bar left a transparent gap under
     it on gesture-nav phones (owner, 2-ene: «se ve separado del pie») */
  .wp-bar:not(.wp-expanded) { height: calc(64px + env(safe-area-inset-bottom, 0px));
    gap: 10px; padding: 0 10px env(safe-area-inset-bottom, 0px); bottom: 0; }
  /* the idle bar is what the owner didn't want on mobile (2-ene): a «Nothing
     playing» strip with dead buttons is pure stolen height. It appears the
     moment something actually plays — web or external — with its controls */
  .wp-bar.wp-idle-mini { display: none; }
  .wp-side-tracks, .wp-side-group { display: none; }
  /* the stage sits flush on the mini-bar: 64 + the safe area the bar now
     swallows (the old 120px still paid for the dead bottomnav — owner,
     2-ene: «el vídeo sigue saliendo lejos del footer») */
  .wp-stage { bottom: calc(64px + env(safe-area-inset-bottom, 0px));
    width: 100vw; border-radius: 0; }
  .wp-stage.stage-fs { bottom: 0; }
  .wp-fanart { display: none; }
  .wp-meta { max-width: 40vw; gap: 8px; }
  .wp-side-label { display: none; }
  .wp-side { width: 40px; }
  .wp-ctl { display: none; }          /* no queue: the skips are surplus */
  .wp-center { flex: 1; min-width: 0; }
  .wp-progress { max-width: none; }
  .wp-time { min-width: 34px; font-size: 10.5px; }
  .wp-full-art { max-width: 82vw; }
}

/* ── touch devices (portrait AND landscape phones, tablets): the fullscreen
   is built for a finger — safe areas respected (the notch and the home
   indicator were eating the chips), bigger targets, roomier skips ── */
@media (pointer: coarse) {
  .wp-fs-ctrls {
    padding: 46px 14px calc(14px + env(safe-area-inset-bottom));
    gap: 4px;
  }
  .wp-fs-top { padding-top: env(safe-area-inset-top); }
  .wp-fs-top .v-btn { min-width: 48px; min-height: 48px; }
  .wp-fs-main { gap: 10px; }
  .wp-fs-main .wp-ctl { display: flex; width: 54px; height: 54px; }
  .wp-fs-main .wp-big { width: 66px; height: 66px; }
  .wp-fs-ctrls .wp-time { font-size: 12.5px; min-width: 40px; }
  .wp-fs-ctrls .v-slider { min-height: 40px; }
  .wp-devchip { padding: 12px 16px; font-size: 14px; }
}
</style>
