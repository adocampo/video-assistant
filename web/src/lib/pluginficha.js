// The card every plugin video item gets — even when the plugin ships no
// detail(). The search/browse row already carries enough for a ficha with a
// screen chooser (title, thumbnail, duration, channel), so the core gives
// every plugin item one instead of playing blind on the current player.
// The full-screen route carries these fields as query params: F5 and pasted
// links still paint the card while the provider's detail() (when it has one)
// fills in the rest.

import { fmtDuration } from './plex.js'

// query for /plugin-ficha from a search/browse item. `ctx` is the optional
// section context ({section, mutations}): the apartado's declared row actions
// ride with the card (the owner, 19-dic — «anadir a Ver más tarde» and «me
// gusta» must be reachable from the ficha, not only from the tile). They
// travel in the query like every other row field, so F5 and pasted links
// paint the same card with the same actions.
export function fichaQuery(item, ctx = null) {
  const q = { ref: item.ref }
  if (item.title) q.title = String(item.title)
  if (item.poster) q.poster = String(item.poster)
  const s = Math.round(Number(item.duration)
                       || Math.round(Number(item.duration_ms || 0) / 1000))
  if (s > 0) q.dur = String(s)
  const chan = item.channel || item.program || ''
  if (chan) q.channel = String(chan)
  if (item.live) q.live = '1'
  // the resume marks ride with the row: the grid item already carries the
  // merged truth (the core grafted it), so even a card opened from scratch
  // knows where the video was left — the detail's own graft adds VA's
  // ledger, and Play takes the larger of the two (resumeStartOf)
  const pct = Math.round(Number(item.progress_pct) || 0)
  if (pct > 0) q.pct = String(pct)
  const rs = Math.round(Number(item.resume_seconds) || 0)
  if (rs > 0) q.rs = String(rs)
  const muts = cleanMutations(ctx?.mutations)
  if (ctx?.section && muts.length) {
    q.sec = String(ctx.section)
    q.mut = JSON.stringify(muts)
  }
  return q
}

// only what the endpoint needs, nothing invented on the way: an action id is
// required, the rest is the plugin's own text
function cleanMutations(list) {
  return (Array.isArray(list) ? list : [])
    .filter((m) => m && typeof m.action === 'string' && m.action)
    .map((m) => {
      const out = { action: String(m.action) }
      for (const k of ['label', 'icon', 'confirm', 'kind'])
        if (m[k] != null) out[k] = String(m[k])
      return out
    })
}

// the row actions a route-opened ficha wears: the apartado they were declared
// on plus the actions themselves, read back from the query. Junk or nothing:
// no actions (the card is still a perfectly honest ficha without them).
export function fichaActions(query) {
  const section = String(query?.sec || '')
  if (!section || !query?.mut) return null
  let parsed
  try { parsed = JSON.parse(String(query.mut)) } catch { return null }
  const mutations = cleanMutations(parsed)
  return mutations.length ? { section, mutations } : null
}

// the item a route-opened ficha paints from its query (empty beyond ref when
// the link carried nothing: detail() is then the only source)
export function fichaItem(query) {
  const it = { ref: String(query.ref || '') }
  if (query.title) it.title = String(query.title)
  if (query.poster) it.poster = String(query.poster)
  const s = Math.round(Number(query.dur) || 0)
  if (s > 0) it.duration_ms = s * 1000
  if (query.channel) it.channel = String(query.channel)
  if (query.live) it.live = true
  const pct = Math.round(Number(query.pct) || 0)
  if (pct > 0) it.progress_pct = pct
  const rs = Math.round(Number(query.rs) || 0)
  if (rs > 0) it.resume_seconds = rs
  return it
}

// Where Play starts a plugin VOD: the resume point the row carried and the
// one the detail grafted from VA's ledger are two sources of the same truth
// (the provider's mark at load vs. what was watched HERE) — the larger wins,
// the owner's pact. A LIVE item never resumes: its start= counts seconds
// back from the edge, a different animal entirely (see isLiveTarget).
export function resumeStartOf(rowItem, detail) {
  if ((rowItem && rowItem.live) || (detail && detail.live)) return 0
  const a = Math.round(Number(rowItem && rowItem.resume_seconds) || 0)
  const b = Math.round(Number(detail && detail.resume_seconds) || 0)
  return Math.max(0, a, b)
}

// Hot-swap position semantics (the e7bdf2c recipe): a LIVE plugin stream
// counts seconds back from the edge (the relay cuts its DVR window there);
// a plugin VOD file counts from its own start (the web seeks natively). The
// item's own `live` flag decides; a DVR window means live too (contexts
// persisted before the flag existed keep the old live semantics).
export function isLiveTarget(target, dvrSeconds) {
  if (!target || target.kind !== 'plugin') return false
  return !!target.live || (dvrSeconds || 0) > 0
}

// The channel the video belongs to, as the ficha wears it: the plugin
// announces channel_ref + channel_name (docs/plugins.md) and with a ref the
// name is a door — clicking it opens the channel's own card. No ref, no
// link: a name that goes nowhere must not dress as one.
export function channelLinkOf(d) {
  const ref = String(d?.channel_ref || '').trim()
  const name = String(d?.channel_name || d?.channel || '').trim()
  return ref && name ? { ref, name } : null
}

// The «Detalles del archivo» block of a plugin card, from what the plugin
// really announced — never from what the section would like to show. Each
// row is {k, v} with k the label key under `detail.`; an empty answer means
// the section has nothing to say and its header stays hidden.
export function mediaRowsOf(d, { providerName = '' } = {}) {
  const rows = []
  if (providerName) rows.push({ k: 'viaSource', v: providerName })
  // the resolve's honest file facts (docs/plugins.md): what the stream
  // about to play actually is — codecs, container, size. Every key optional:
  // a live HLS announces live+container and nothing else, and that is told.
  const f = (d?.file && typeof d.file === 'object') ? d.file : {}
  const ms = Number(d?.duration_ms) || 0
  const fileSec = Number(f.duration) || 0
  if (ms > 0) rows.push({ k: 'duration', v: fmtDuration(ms) })
  else if (fileSec > 0) rows.push({ k: 'duration', v: fmtDuration(fileSec * 1000) })
  // the announced ladder in one line: one step names itself, a staircase
  // shows its range (144–720p) — the selector beside the Play is the detail.
  // Without a ladder, the file's own resolutions answer the same question.
  const quals = (Array.isArray(d?.qualities) ? d.qualities : [])
    .map((q) => Number(q?.q)).filter((q) => q > 0)
  const ladder = quals.length ? quals
    : (Array.isArray(f.resolutions) ? f.resolutions : [])
      .map((q) => Number(q)).filter((q) => q > 0)
  if (ladder.length) {
    const lo = Math.min(...ladder), hi = Math.max(...ladder)
    rows.push({ k: 'quality', v: lo === hi ? `${hi}p` : `${lo}–${hi}p` })
  }
  const word = (x) => String(x || '').trim()
  if (word(f.video_codec)) rows.push({ k: 'videoCodec', v: word(f.video_codec) })
  if (word(f.audio_codec)) rows.push({ k: 'audioCodec', v: word(f.audio_codec) })
  if (word(f.container)) rows.push({ k: 'container', v: word(f.container).toUpperCase() })
  const mb = Number(f.size_mb) || 0
  if (mb > 0) {
    rows.push({ k: 'size', v: mb >= 1024
      ? `${(mb / 1024).toFixed(1).replace('.', ',')} GB`
      : `${Math.round(mb)} MB` })
  }
  const trackLine = (list) => (Array.isArray(list) ? list : [])
    .map((x) => String(x?.name || x?.language || x?.lang || '').trim())
    .filter(Boolean).join(' · ')
  const aud = trackLine(d?.audio)
  if (aud) rows.push({ k: 'audio', v: aud })
  const subs = trackLine(d?.subtitles)
  if (subs) rows.push({ k: 'subtitles', v: subs })
  const dir = String(d?.director || '').trim()
  if (dir) rows.push({ k: 'director', v: dir })
  return rows
}
