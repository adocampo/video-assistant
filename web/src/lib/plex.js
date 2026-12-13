// Plex data helpers for the SPA.

// Posters/backdrops served by our proxy: the Plex token never sees the browser
export function imgUrl(libId, path) {
  if (!path) return ''
  // file libraries bring TMDB thumbnails (absolute URL): as-is
  if (/^https?:\/\//.test(path)) return path
  return `/api/plex/image/${libId}?path=${encodeURIComponent(path)}`
}

// duration in ms → "1h 42m" / "23m"
export function fmtDuration(ms) {
  if (!ms) return ''
  const s = Math.round(ms / 1000)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`
}
