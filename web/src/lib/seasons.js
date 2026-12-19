// The series shape of a detail card. The contract doesn't change for the
// plugin (detail() still answers episodes[] + episodes_more): the house
// reads the season markers the source already ships — va-pluto's episodes
// carry `season`/`episode` and its card declares `seasons` — and dresses
// the flat list as a season list: one row per season, expanding on click,
// with the source's own pagination behind it (va-pluto pages BY SEASON:
// detail(ref, page) answers the page-th season's episodes and announces
// which one it is with `season`). A card whose episodes carry no season
// marker (a channel, a va-tve program) stays the flat grid it always was:
// nothing is invented, the season list only exists when the data says so.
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
