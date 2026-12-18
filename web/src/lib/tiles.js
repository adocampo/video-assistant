// The one tile every plugin grid wears — channel videos, hub sections,
// playlist cards (owner, lot 4: the personal sections render «como el grid
// de canal»: 16:9 thumb, title, and the YouTube sub line
// channel · date · views). Everything degrades honestly: a row without a
// date or a view count paints neither and nothing is ever invented — the
// same rule the channel grid has worn since the canal-grid lot.
import { compactCount, uploadLabel } from './channel.js'

// fmt carries the words and the clock, so the function stays pure and the
// node tests can pin the ladder: { locale, now?, dayBefore?, viewsLabel?(n) }
export function tileFrom(item, { locale, now, dayBefore = '',
                                 viewsLabel = (n) => n } = {}) {
  const date = uploadLabel(item.upload_date, locale, now, dayBefore)
  const views = compactCount(item.view_count, locale)
  const sub = [item.channel || item.program || '', date,
               views ? viewsLabel(views) : ''].filter(Boolean).join(' · ')
  // duration_ms is the episode shape, duration (seconds) the search/browse one
  const dur = Math.round(Number(item.duration_ms)
                         || Number(item.duration) * 1000 || 0)
  // the resume marks (the core's merged truth: the plugin's announcement and
  // VA's own ledger, the larger wins): progress_pct paints the bar on the
  // thumb, resume_seconds is where Play starts. Absent or zero: no bar, play
  // from zero — nothing is invented, same rule as the date and the views.
  const pct = Math.min(100, Math.max(0, Math.round(Number(item.progress_pct) || 0)))
  const resume = Math.max(0, Math.round(Number(item.resume_seconds) || 0))
  return {
    key: String(item.ref ?? item.title ?? ''),
    poster: item.poster || '',
    title: String(item.title || item.ref || ''),
    sub,
    duration_ms: dur,
    audio_only: !!item.audio_only,
    live: !!item.live,
    progress: pct > 0 ? pct / 100 : 0,
    resume_seconds: resume,
    raw: item,   // the opaque item comes back on click: the view routes it
  }
}

// The keys for a grid that can lose a row in place (the «Dejar de seguir»
// on the Suscripciones grid): the ref is the identity, never the index.
// With the index in the key, deleting one tile renames every key after it
// — Vue remounts those tiles instead of sliding them up into the gap, and
// the goodbye animation dies. A ref that repeats (rare: a page can carry
// a twin) gets a suffix from its second appearance on, so the first key
// stays the bare ref and a removal never cascades renames.
export function uniqueTileKeys(items) {
  const seen = new Map()
  return (items || []).map((it) => {
    const base = String(it?.ref || it?.title || '')
    const n = (seen.get(base) || 0) + 1
    seen.set(base, n)
    return n === 1 ? base : `${base}#${n}`
  })
}
