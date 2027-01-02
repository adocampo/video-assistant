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

// A plugin's track name is the service's own word, and services are not
// always tidy: Disney+ labels its forced subs with raw codes like
// «fr-FR--forced--» (owner, 2-ene: «los subs no salen siempre con el
// nombre del idioma en bonito»). A name that is really a dressed-up
// language code gets rewritten through Intl — in the UI's language — and
// the forced flag survives as a suffix; any name with a word in it stays
// exactly as the service wrote it («Spanish (Latin America)» is Disney's
// own and earns its keep).
const RAW_CODE = /^[a-z]{2,3}(?:[-_][a-z0-9]{1,4})*(?:--?forced--?)?$/i
// the private-use codes the house uses for «original version» (RTVE labels
// its V.O. tracks qaa/mul): no Intl name exists for them, and V.O. reads
const SPECIAL = { qaa: 'V.O.', qav: 'V.O.', mul: 'V.O.' }
export function looksRaw (name) {
  const n = String(name || '').trim()
  return !n || RAW_CODE.test(n)
}
export function trackLabel (name, language) {
  const n = String(name || '').trim()
  if (!looksRaw(n)) return n
  const sp = SPECIAL[String(language || '').toLowerCase()]
  if (sp) return sp
  const base = langName(language || n) || n || String(language || '')
  if (!base) return n
  return /forced/i.test(n)
    ? `${base} (${i18n.global.t('play.forced')})`
    : base
}
