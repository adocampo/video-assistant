// Nombre de idioma en el idioma de la UI: 'es' → 'español' (es) / 'Spanish'
// (en). Intl.DisplayNames cubre todo ISO 639 sin mantener diccionarios.
import { i18n } from '../i18n'

const byLocale = new Map()
function names (loc) {
  if (!byLocale.has(loc)) {
    try { byLocale.set(loc, new Intl.DisplayNames([loc], { type: 'language' })) }
    catch { byLocale.set(loc, null) }
  }
  return byLocale.get(loc)
}

// 'es-419' → base 'es'; si el código no existe, devuelve el tag en mayúsculas
export function langName (tag) {
  if (!tag) return ''
  const base = String(tag).split(/[-_]/)[0].toLowerCase()
  const n = names(i18n.global.locale.value)?.of(base)
  if (!n || n.toLowerCase() === base) return String(tag).toUpperCase()
  return n.charAt(0).toUpperCase() + n.slice(1)
}

// para objetos Stream de Plex (audio o subtítulo): etiqueta legible siempre
export function streamLang (s) {
  return langName(s?.languageTag) || s?.language || '?'
}
