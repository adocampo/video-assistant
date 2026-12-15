// The card every plugin video item gets — even when the plugin ships no
// detail(). The search/browse row already carries enough for a ficha with a
// screen chooser (title, thumbnail, duration, channel), so the core gives
// every plugin item one instead of playing blind on the current player.
// The full-screen route carries these fields as query params: F5 and pasted
// links still paint the card while the provider's detail() (when it has one)
// fills in the rest.

// query for /plugin-ficha from a search/browse item
export function fichaQuery(item) {
  const q = { ref: item.ref }
  if (item.title) q.title = String(item.title)
  if (item.poster) q.poster = String(item.poster)
  const s = Math.round(Number(item.duration)
                       || Math.round(Number(item.duration_ms || 0) / 1000))
  if (s > 0) q.dur = String(s)
  const chan = item.channel || item.program || ''
  if (chan) q.channel = String(chan)
  if (item.live) q.live = '1'
  return q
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
  return it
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
