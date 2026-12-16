// The channel card: the channel_meta a detail() declares (avatar, @handle,
// counts, description — docs/plugins.md) and the relative labels the grid
// tiles carry (upload date, compact counts). Everything degrades honestly:
// what the plugin doesn't send never gets painted, and a channel without
// channel_meta is just a plain card with its list.

// the declared meta, sanitized — null means "not a channel card"
export function channelMeta(detail) {
  const m = detail?.channel_meta
  if (!m || typeof m !== 'object' || Array.isArray(m)) return null
  const out = {}
  if (m.avatar) out.avatar = String(m.avatar)
  if (m.handle) out.handle = String(m.handle)
  const subs = Math.round(Number(m.subscribers))
  if (Number.isFinite(subs) && subs > 0) out.subscribers = subs
  const vids = Math.round(Number(m.videos))
  if (Number.isFinite(vids) && vids > 0) out.videos = vids
  if (m.description) out.description = String(m.description)
  return Object.keys(out).length ? out : null
}

// «1,9 M» in the user's own locale; junk stays empty
export function compactCount(n, locale) {
  const v = Math.round(Number(n))
  if (!Number.isFinite(v) || v <= 0) return ''
  return new Intl.NumberFormat(locale, { notation: 'compact' }).format(v)
}

// upload_date (YYYYMMDD, yt-dlp's own shape) → «hace 5 días» style; beyond
// a year it's an ordinary date, and junk stays empty
export function uploadLabel(uploadDate, locale, now = Date.now()) {
  const s = String(uploadDate || '')
  if (!/^\d{8}$/.test(s)) return ''
  const mo = +s.slice(4, 6)
  const dd = +s.slice(6, 8)
  if (mo < 1 || mo > 12 || dd < 1 || dd > 31) return ''
  const d = new Date(+s.slice(0, 4), mo - 1, dd)
  if (Number.isNaN(d.getTime())) return ''
  const day = 86400000
  const days = Math.floor((now - d.getTime()) / day)
  if (days < 0) return d.toLocaleDateString(locale)
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' })
  if (days < 7) return rtf.format(-days, 'day')
  if (days < 31) return rtf.format(-Math.floor(days / 7), 'week')
  if (days < 365) return rtf.format(-Math.floor(days / 30), 'month')
  return d.toLocaleDateString(locale)
}
