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

// The shapes a plugin's upload_date arrives in: YYYYMMDD (yt-dlp's own),
// YYYYMMDDHHMMSS, ISO ('2026-03-12', '2026-03-12T18:30[:30]', 'Z' honored)
// and epoch seconds or milliseconds. `dayOnly` marks the ones that carry no
// clock: they can never claim «hace 5 minutos», the day is all they know.
export function parseUpload(v) {
  const s = String(v ?? '').trim()
  let m
  if (/^\d{8}$/.test(s)) {
    const mo = +s.slice(4, 6)
    const dd = +s.slice(6, 8)
    if (mo < 1 || mo > 12 || dd < 1 || dd > 31) return null
    const d = new Date(+s.slice(0, 4), mo - 1, dd)
    return Number.isNaN(d.getTime()) ? null : { d, dayOnly: true }
  }
  if (/^\d{14}$/.test(s)) {
    const d = new Date(+s.slice(0, 4), +s.slice(4, 6) - 1, +s.slice(6, 8),
                        +s.slice(8, 10), +s.slice(10, 12), +s.slice(12, 14))
    return Number.isNaN(d.getTime()) ? null : { d, dayOnly: false }
  }
  if (/^\d{10,13}$/.test(s)) {
    const ms = s.length <= 10 ? Number(s) * 1000 : Number(s)
    const d = new Date(ms)
    return Number.isNaN(d.getTime()) ? null : { d, dayOnly: false }
  }
  m = s.match(/^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?(Z)?$/)
  if (m) {
    const [, y, mo, dd, hh, mi, ss, z] = m
    if (+mo < 1 || +mo > 12 || +dd < 1 || +dd > 31) return null
    const d = z && hh
      ? new Date(Date.UTC(+y, +mo - 1, +dd, +hh, +mi || 0, +ss || 0))
      : hh
        ? new Date(+y, +mo - 1, +dd, +hh, +mi || 0, +ss || 0)
        : new Date(+y, +mo - 1, +dd)
    return Number.isNaN(d.getTime()) ? null : { d, dayOnly: !hh }
  }
  return null
}

// upload_date → the label YouTube itself would wear: minutes and hours while
// today lasts, «ayer», «antes de ayer», days up to a week, weeks up to a
// month — and from there the absolute date («12 de marzo de 2024»), which is
// exactly where YouTube stops being relative (~1 month). `dayBefore` is the
// house's own words for the day before yesterday (Intl only knows «ayer»);
// without it the plain relative stands. Junk stays empty: a row without a
// date paints no date — never an invented one, never a broken gap.
export function uploadLabel(uploadDate, locale, now = Date.now(), dayBefore = '') {
  const p = parseUpload(uploadDate)
  if (!p) return ''
  const { d, dayOnly } = p
  // YouTube counts («hace 5 minutos», «hace 1 semana»); only the day ladder
  // gets the auto words («hoy», «ayer»). numeric:'auto' would say «la semana
  // pasada», which is not what the grid wears.
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: 'auto' })
  const num = new Intl.RelativeTimeFormat(locale, { numeric: 'always' })
  const abs = () => new Intl.DateTimeFormat(
    locale, { day: 'numeric', month: 'long', year: 'numeric' }).format(d)
  const diff = now - d.getTime()
  if (diff < 0) return abs()        // a future date doesn't claim «in N days»
  if (!dayOnly) {
    const mins = Math.floor(diff / 60000)
    if (mins < 60) return num.format(-Math.max(mins, 1), 'minute')
    const hours = Math.floor(mins / 60)
    if (hours < 24) return num.format(-hours, 'hour')
  }
  // calendar days: «ayer» is yesterday's date, not 24 h of debt
  const midnight = (ms) => {
    const x = new Date(ms)
    return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  }
  const days = Math.round((midnight(now) - midnight(d.getTime())) / 86400000)
  if (days <= 0) return rtf.format(0, 'day')          // «hoy»
  if (days === 1) return rtf.format(-1, 'day')        // «ayer»
  if (days === 2) return dayBefore || rtf.format(-2, 'day')
  if (days < 7) return rtf.format(-days, 'day')
  if (days <= 30) return num.format(-Math.floor(days / 7), 'week')
  return abs()
}
