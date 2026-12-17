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
  return {
    key: String(item.ref ?? item.title ?? ''),
    poster: item.poster || '',
    title: String(item.title || item.ref || ''),
    sub,
    duration_ms: dur,
    audio_only: !!item.audio_only,
    live: !!item.live,
    raw: item,   // the opaque item comes back on click: the view routes it
  }
}
