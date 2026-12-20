// The series shape of a detail card. The contract doesn't change for the
// plugin (detail() still answers episodes[] + episodes_more): the house
// reads the season markers the source already ships — va-pluto's episodes
// carry `season`/`episode` and its card declares `seasons` — and dresses
// the flat list as a season list: one row per season, expanding on click,
// with the source's own pagination behind it (va-pluto pages BY SEASON:
// detail(ref, page) answers the page-th season's episodes and announces
// which one it is with `season`). A card whose episodes carry no season
// marker (a channel, a va-tve program) stays the flat grid it always was:
// nothing is invented, the season list only exists when the data says so —
// with one exception the owner asked for (20-dic): when the TMDB enrichment
// matches a flat card to a real multi-season series, the house cuts the
// flat list into those seasons itself (tmdbSeasonPlan + groupFlatBySeasons).
import { fmtDuration } from './plex.js'

const seasonNum = (x) => {
  const n = parseInt(x, 10)
  return Number.isFinite(n) && n >= 0 ? n : null
}

// The seasons the card is made of: every number the episodes (or the page
// marker) announce, filled up to the declared count. Sorted, no repeats.
// Empty when nothing marks a season — that card has no seasons to show.
export function seasonNumbers(card) {
  if (!card || card.channel_meta) return []
  const marks = new Set()
  for (const e of card.episodes || []) {
    const n = seasonNum(e?.season)
    if (n !== null) marks.add(n)
  }
  const page = seasonNum(card.season)
  if (page !== null) marks.add(page)
  if (!marks.size) return []
  const all = new Set(marks)
  const count = Math.max(0, Math.floor(Number(card.seasons) || 0))
  for (let i = 1; i <= count; i++) all.add(i)
  return [...all].sort((a, b) => a - b)
}

// Is this card a series (season list) or a flat list (channel, program)?
// Only the markers decide: a declared count alone is not enough, because
// va-tve programs declare `seasons` while their episodes arrive as one
// flat, unpaginable list — those keep the grid they've always worn.
export function isSeasonCard(card) {
  return seasonNumbers(card).length > 0
}

// Which TMDB shelf a card belongs to: markers, a declared season count, a
// program type that says «series», or episodes themselves all dress the card
// as TV. A flat va-tve program declaring 6 seasons is a series even unmarked
// — the kind decides what the core searches, and «La Promesa» with 6 seasons
// belongs on TV, not next to the short film that shares its name (owner,
// 20-dic). And since the 20-dic one-template rule, a card that arrives WITH
// episodes is a series whatever its label says: «Orilla Sur» (an
// «Informativos» with 15 episodes) belongs on the TV shelf, not next to
// whatever movie shares its name.
export function enrichKindOf(card) {
  if (!card) return 'movie'
  if (isSeasonCard(card)) return 'tv'
  if (Number(card.seasons) > 1) return 'tv'
  if ((card.episodes || []).length) return 'tv'
  return /serie/i.test(String(card.program_type || '')) ? 'tv' : 'movie'
}

// The TMDB season plan for a FLAT card: when the enrichment matched it to
// a TV series with a real season structure, the house groups the episodes
// itself (La Promesa is a 6-season series even when RTVE ships 977 rows
// without markers). The source's own markers always win (that card pages
// by season on its own); a card TMDB doesn't know, or knows as one season,
// keeps the flat grid — documentary programs stay as they were.
export function tmdbSeasonPlan(card, enrich) {
  if (!card || card.channel_meta || isSeasonCard(card)) return []
  if (!enrich || !enrich.tmdb_id || enrich.kind !== 'tv') return []
  if (!(card.episodes || []).length) return []
  const plan = (enrich.seasons || [])
    .map((s) => ({ n: seasonNum(s.season),
                   count: Math.floor(Number(s.episode_count) || 0),
                   title: s.title || '', poster: s.poster || '' }))
    .filter((s) => s.n !== null && s.n >= 1 && s.count > 0)
    .sort((a, b) => a.n - b.n)
  return plan.length >= 2 ? plan : []
}

// The one-template rule (owner, 20-dic): every card with episodes wears the
// series shape. A card with its own markers wears its seasons; a flat card
// TMDB matched to a real series wears TMDB's plan; a flat card TMDB doesn't
// know (Orilla Sur: 15 episodes, no TMDB card at all) doesn't get the old
// flat dump — its episodes ride ONE «Única temporada» row that expands like
// any other. Channels and live streams stay out: their subject is the
// channel or the broadcast, not a series without season markers.
export function singleSeasonOf(card, enrich) {
  if (!card || card.channel_meta || card.live) return false
  if (isSeasonCard(card)) return false
  if (tmdbSeasonPlan(card, enrich).length) return false
  return (card.episodes || []).length > 0
}

const TRAIL_NUM = /(\d+)\s*$/

// Cut a flat episode list into the plan: the episodes are ordered by the
// number their title carries («Episodio 972» → 972; a list that doesn't
// number itself rides reversed, the sources answer newest-first) and the
// plan's cumulative counts do the cutting. What spills past the plan
// travels with the last season: a source with more episodes than TMDB
// knows about says so there, honestly. Each season comes out ascending.
export function groupFlatBySeasons(episodes, plan) {
  const eps = (episodes || []).filter(Boolean)
  if (!plan?.length || !eps.length) return {}
  const num = (e) => {
    const m = TRAIL_NUM.exec(String(e.title || ''))
    return m ? Number(m[1]) : null
  }
  const ordered = eps.every((e) => num(e) !== null)
    ? [...eps].sort((a, b) => num(a) - num(b))
    : [...eps].reverse()
  const out = {}
  let i = 0
  plan.forEach((s, k) => {
    const take = k === plan.length - 1 ? ordered.length - i : s.count
    out[s.n] = ordered.slice(i, i + take)
    i += take
  })
  return out
}

// The episodes that belong to one season: its own markers decide; a row
// without a marker rides with every page (it can't be placed anywhere
// else) — the honest home for a source that marks some rows and not others.
export function episodesOfSeason(episodes, n) {
  return (episodes || []).filter((e) => {
    const s = seasonNum(e?.season)
    return s === null || s === n
  })
}

// Which page of the source holds season n: the pages walk the seasons in
// the declared order (page 0 = the first season), so the page is the
// season's index in the plan. -1 when the number isn't part of the plan.
export function seasonPage(numbers, n) {
  return (numbers || []).indexOf(n)
}

// The season's episodes arrive labelled «T1 · E2 — title» by some sources
// (va-pluto): inside a season row the number rides on its own, so the
// prefix is stripped and the label stands clean.
const EP_PREFIX = /^T\d+\s*[·.:-]\s*E\d+\s*[—–-]?\s*/i
export function epRowFrom(e) {
  const num = seasonNum(e?.episode)
  const title = String(e?.title || e?.ref || '').replace(EP_PREFIX, '')
  const dur = Math.round(Number(e?.duration_ms)
                         || Number(e?.duration) * 1000 || 0)
  return {
    key: String(e?.ref ?? e?.title ?? ''),
    num: num !== null && num > 0 ? num : null,
    title,
    thumb: e?.poster || '',
    meta: dur ? fmtDuration(dur) : '',
    summary: String(e?.synopsis || e?.description || ''),
    raw: e,   // the opaque row comes back on click: the card routes it
  }
}
