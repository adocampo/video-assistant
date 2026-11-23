// Helpers de datos Plex para la SPA.

// Pósters/fondos servidos por nuestro proxy: el token de Plex nunca ve el navegador
export function imgUrl(libId, path) {
  if (!path) return ''
  // las librerías de ficheros traen miniaturas de TMDB (URL absoluta): tal cual
  if (/^https?:\/\//.test(path)) return path
  return `/api/plex/image/${libId}?path=${encodeURIComponent(path)}`
}

// duración en ms → "1h 42m" / "23m"
export function fmtDuration(ms) {
  if (!ms) return ''
  const s = Math.round(ms / 1000)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  return h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m`
}
