// Language name in the UI language: 'es' → 'español' (es) / 'Spanish' (en).
// Intl.DisplayNames covers all of ISO 639 without maintaining dictionaries.
import { i18n } from '../i18n'

const byLocale = new Map()
function names (loc) {
  if (!byLocale.has(loc)) {
    try { byLocale.set(loc, new Intl.DisplayNames([loc], { type: 'language' })) }
    catch { byLocale.set(loc, null) }
  }
  return byLocale.get(loc)
}

// 'es-419' → base 'es'; if the code doesn't exist, returns the tag uppercased
export function langName (tag) {
  if (!tag) return ''
  const base = String(tag).split(/[-_]/)[0].toLowerCase()
  const n = names(i18n.global.locale.value)?.of(base)
  if (!n || n.toLowerCase() === base) return String(tag).toUpperCase()
  return n.charAt(0).toUpperCase() + n.slice(1)
}

// for Plex Stream objects (audio or subtitle): always a readable label
export function streamLang (s) {
  return langName(s?.languageTag) || s?.language || '?'
}
