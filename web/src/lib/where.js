// Where-to-watch: the client of the core's «Otras formas de ver».
// The card asks once per title (the answers are cached server-side a day and
// here in memory for the session); the grid asks in batch and paints the
// cyan frame wherever a service the house has a plugin for carries the title.
import { api } from './api.js'

const _card = new Map()    // "kind:id" → services (session memory)
const _mine = new Map()    // "kind:id" → the services with a VA plugin

export async function whereFor (kind, id) {
  const key = `${kind}:${id}`
  if (_card.has(key)) return _card.get(key)
  try {
    const d = await api.get(`/api/tmdb/where/${kind}/${id}`)
    const services = d?.services || []
    _card.set(key, services)
    return services
  } catch { return [] }
}

// The grid's frames: { "kind:id": [services with a plugin] }. A page that
// fails paints no frames: the grid never waits on TMDB twice for its own look.
export async function whereMine (items) {
  const fresh = items.filter((i) => i.kind && i.tmdb_id && !_mine.has(`${i.kind}:${i.tmdb_id}`))
  if (fresh.length) {
    try {
      const d = await api.post('/api/tmdb/where/batch',
        { items: fresh.map((i) => ({ kind: i.kind, tmdb_id: i.tmdb_id })) })
      for (const [k, v] of Object.entries(d?.where || {})) _mine.set(k, v)
    } catch { /* no frames this round */ }
  }
  const out = {}
  for (const i of items) {
    const k = `${i.kind}:${i.tmdb_id}`
    if (_mine.has(k)) out[k] = _mine.get(k)
  }
  return out
}

// One click from a service logo into the plugin: the core searches the title
// in the plugin that fronts that service and answers the ref (or the search
// to fall back on when the catalogs drifted).
export async function whereOpen (kind, id, providerId, title, year) {
  try {
    return await api.get(`/api/tmdb/where/${kind}/${id}/open`,
      { provider_id: String(providerId), title, year: String(year || '') })
  } catch { return { found: null, search: title } }
}

// The band's logos, one per house service: TMDB sometimes tags the same
// title with two ids of one service (Movistar 2241 «Plus+» and 149
// «Ficción Total») and the band would repeat the logo. `exclude` drops the
// service whose ficha we're already in.
export function whereDistinct (services, exclude) {
  const seen = new Set(exclude ? [exclude] : [])
  const out = []
  for (const s of services || []) {
    const provs = (s.va || []).map((v) => v.provider)
    if (!provs.length || provs.some((p) => seen.has(p))) continue
    provs.forEach((p) => seen.add(p))
    out.push(s)
  }
  return out
}

// The package word under a logo: subscription, free with ads, or rent/buy.
export function wherePkgKey (pkg) {
  return { flatrate: 'where.sub', free: 'where.free', ads: 'where.free',
           buy: 'where.buy' }[pkg] || 'where.sub'
}
