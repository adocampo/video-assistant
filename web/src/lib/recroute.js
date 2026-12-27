// Recommendation grids: a card you already own, or that streams on a service
// the house has a plugin for, opens that source directly — the TMDB ficha is
// the honest fallback, not a stop on the way to what is already yours (the
// owner, 27-dic: «que la tarjeta me lleve a donde la tengo, no a dar dos
// saltos por la ficha de TMDB»). The pages keep their own owned maps (they
// already had them); this file is the where scan's shape and the click.
import { whereOpen } from './where'

// One click on a rec card. `own` is the /api/inlibrary copy (if any) and
// `services` the plugin-backed where answers: owned → its library ficha; on
// your service → the plugin's ficha (the core resolves the ref; when the
// catalogs drifted, the honest stop is the search); neither → false, and the
// caller keeps its usual TMDB route.
export async function recOpen (item, own, services, router) {
  if (own?.library_id) {
    router.push(item.kind === 'tv'
      ? `/series/${own.library_id}/${own.ratingKey}`
      : `/movie/${own.library_id}/${own.ratingKey}`)
    return true
  }
  const s = services?.[0]          // the where list comes ranked: subscription first
  if (!s) return false
  const r = await whereOpen(item.kind, item.tmdb_id, s.provider_id,
                            item.title, item.year)
  const f = r?.found
  if (f) {
    const q = { ref: f.ref, title: f.title }
    if (f.poster) q.poster = f.poster
    router.push({ path: `/plugin-ficha/${f.plugin_id}/${f.provider}`, query: q })
    return true
  }
  router.push(`/search?q=${encodeURIComponent(r?.search || item.title || '')}`)
  return true
}

// The row extras a RecGrid wears for a marked card: the cyan frame and the
// service chip, only where the green owned band isn't already speaking
// (what you have beats what you could stream).
export function recMarks (ownedHit, services) {
  const best = !ownedHit && services?.length ? services[0] : null
  return {
    svc: best?.logo ? { logo: best.logo, name: best.name } : null,
    cls: { where: !!best },
  }
}
