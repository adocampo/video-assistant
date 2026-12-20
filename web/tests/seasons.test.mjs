// The series shape of a plugin card (seasons.js): the contract stays
// episodes[] + episodes_more — the house reads the season markers and
// dresses the flat list as a season list. What the data doesn't say is
// never invented: no markers, no seasons (the flat grid stays).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { seasonNumbers, isSeasonCard, episodesOfSeason, seasonPage,
         epRowFrom, enrichKindOf, tmdbSeasonPlan, groupFlatBySeasons,
         singleSeasonOf } from '../src/lib/seasons.js'

// the va-pluto shape: the card declares the count, page 0 carries season 1
const plutoShow = {
  title: 'La Casa',
  seasons: 2,
  season: 1,
  episodes: [
    { ref: 'ep:1:1:1', title: 'T1 · E1 — Piloto', season: 1, episode: 1,
      poster: '/a.jpg', duration_ms: 1500000, synopsis: 'Uno' },
    { ref: 'ep:1:1:2', title: 'T1 · E2 — Segundo', season: 1, episode: 2 },
  ],
  episodes_more: true,
}

test('seasonNumbers: markers + declared count, sorted and unique', () => {
  assert.deepEqual(seasonNumbers(plutoShow), [1, 2])
  // markers beyond the declared count still stand (specials, season 0)
  const odd = { episodes: [{ season: 0 }, { season: 3 }], seasons: 1 }
  assert.deepEqual(seasonNumbers(odd), [0, 1, 3])
})

test('seasonNumbers: no markers, no seasons — the flat grid stays', () => {
  // the va-tve case: it DECLARES seasons but its episodes arrive flat and
  // unmarked, one page with no per-season pagination: a season list would
  // lie about what the source can answer
  const prog = { seasons: 5, episodes: [{ ref: 'a' }, { ref: 'b' }] }
  assert.deepEqual(seasonNumbers(prog), [])
  assert.equal(isSeasonCard(prog), false)
  // a channel never wears seasons, markers or not
  assert.deepEqual(seasonNumbers({ channel_meta: { handle: '@x' },
                                   episodes: [{ season: 1 }] }), [])
})

test('isSeasonCard: markers make the series', () => {
  assert.equal(isSeasonCard(plutoShow), true)
  // the page marker alone counts: an empty first season is still a season
  assert.equal(isSeasonCard({ seasons: 2, season: 1, episodes: [] }), true)
  assert.equal(isSeasonCard(null), false)
  assert.equal(isSeasonCard({ episodes: [{ ref: 'x' }] }), false)
})

test('episodesOfSeason: markers place the rows; unmarked rows ride along', () => {
  const eps = [{ season: 1, ref: 'a' }, { season: 2, ref: 'b' }, { ref: 'c' }]
  assert.deepEqual(episodesOfSeason(eps, 1).map((e) => e.ref), ['a', 'c'])
  assert.deepEqual(episodesOfSeason(eps, 2).map((e) => e.ref), ['b', 'c'])
  assert.deepEqual(episodesOfSeason(null, 1), [])
})

test('seasonPage: the pages walk the seasons in order (page 0 = first)', () => {
  assert.equal(seasonPage([1, 2], 1), 0)
  assert.equal(seasonPage([1, 2], 2), 1)
  assert.equal(seasonPage([2, 7], 7), 1)
  assert.equal(seasonPage([1], 5), -1)
})

test('epRowFrom: the number comes out of the label; the row degrades honest', () => {
  const r = epRowFrom(plutoShow.episodes[0])
  assert.equal(r.num, 1)
  assert.equal(r.title, 'Piloto')          // the «T1 · E1 — » prefix is gone
  assert.equal(r.thumb, '/a.jpg')
  assert.equal(r.meta, '25m')
  assert.equal(r.summary, 'Uno')
  assert.equal(r.raw.ref, 'ep:1:1:1')      // the opaque row rides back on click
  // a row without number, art or duration: no invented filler
  const bare = epRowFrom({ title: 'Sueltos', season: 1 })
  assert.equal(bare.num, null)
  assert.equal(bare.title, 'Sueltos')
  assert.equal(bare.meta, '')
  assert.equal(bare.thumb, '')
})

// --- the TMDB-driven shelf and season plan (owner, 20-dic) ------------------

// enrichKindOf: which TMDB shelf the card belongs to
test('enrichKindOf: markers, declared seasons, a series label or episodes mean TV', () => {
  assert.equal(enrichKindOf(plutoShow), 'tv')                 // markers
  assert.equal(enrichKindOf({ seasons: 6, episodes: [] }), 'tv')   // declared
  assert.equal(enrichKindOf({ program_type: 'Series Diarias' }), 'tv')
  // the one-template rule (20-dic): a card that arrives with episodes is a
  // series whatever its label — «Orilla Sur» (Informativos, 15 eps) is TV
  assert.equal(enrichKindOf({ program_type: 'Informativos Noticias',
                              episodes: [{ ref: 'a' }] }), 'tv')
  assert.equal(enrichKindOf({ title: 'Nosferatu' }), 'movie') // the default
  assert.equal(enrichKindOf(null), 'movie')
})

// tmdbSeasonPlan: a flat card matched to a real multi-season series
const promesa = {
  title: 'La Promesa', seasons: 6,
  episodes: Array.from({ length: 5 }, (_, i) => ({ ref: `v${i}`, title: `Episodio ${i + 1}` })),
}
const promesaEnrich = {
  tmdb_id: 212907, kind: 'tv',
  seasons: [{ season: 0, episode_count: 5 }, { season: 1, episode_count: 2 },
            { season: 2, episode_count: 2, poster: '/t2.jpg' }],
}
test('tmdbSeasonPlan: the plan rides when TMDB matched a multi-season tv', () => {
  const plan = tmdbSeasonPlan(promesa, promesaEnrich)
  assert.deepEqual(plan.map((s) => [s.n, s.count]), [[1, 2], [2, 2]])  // specials out
})
test('tmdbSeasonPlan: nothing invented for a movie, a single season or markers', () => {
  assert.deepEqual(tmdbSeasonPlan(promesa, { ...promesaEnrich, kind: 'movie' }), [])
  assert.deepEqual(tmdbSeasonPlan(promesa, { ...promesaEnrich, seasons: [{ season: 1, episode_count: 5 }] }), [])
  assert.deepEqual(tmdbSeasonPlan(plutoShow, promesaEnrich), [])       // markers win
  assert.deepEqual(tmdbSeasonPlan(promesa, null), [])
  assert.deepEqual(tmdbSeasonPlan({ ...promesa, episodes: [] }, promesaEnrich), [])
})

// groupFlatBySeasons: the flat list cut by the plan's cumulative counts
test('groupFlatBySeasons: numbered titles cut by the plan, ascending', () => {
  const eps = [{ title: 'Episodio 3' }, { title: 'Episodio 1' }, { title: 'Episodio 2' },
               { title: 'Episodio 5' }, { title: 'Episodio 4' }]
  const g = groupFlatBySeasons(eps, [{ n: 1, count: 2 }, { n: 2, count: 2 }])
  assert.deepEqual(g[1].map((e) => e.title), ['Episodio 1', 'Episodio 2'])
  // the last season takes everything left over (a source ahead of TMDB)
  assert.deepEqual(g[2].map((e) => e.title), ['Episodio 3', 'Episodio 4', 'Episodio 5'])
})
test('groupFlatBySeasons: an unnumbered list rides reversed (newest-first source)', () => {
  const eps = [{ title: 'Lo último' }, { title: 'Medio' }, { title: 'El piloto' }]
  const g = groupFlatBySeasons(eps, [{ n: 1, count: 1 }, { n: 2, count: 1 }])
  assert.deepEqual(g[1].map((e) => e.title), ['El piloto'])
  assert.deepEqual(g[2].map((e) => e.title), ['Medio', 'Lo último'])
})

// singleSeasonOf: the one-template rule (owner, 20-dic) — a flat card TMDB
// doesn't know doesn't get the old flat dump: its episodes ride one
// «Única temporada» row that expands like any other
test('singleSeasonOf: a flat episode card without a plan gets one season', () => {
  const orilla = { title: 'Orilla Sur', program_type: 'Informativos Noticias',
                   seasons: 0, episodes: [{ ref: 'a' }, { ref: 'b' }] }
  assert.equal(singleSeasonOf(orilla, null), true)          // no TMDB at all
  assert.equal(singleSeasonOf(orilla, { tmdb_id: 1, kind: 'movie' }), true)
  // markers or a real TMDB plan already dress the card: no single season
  assert.equal(singleSeasonOf(plutoShow, null), false)
  assert.equal(singleSeasonOf(promesa, promesaEnrich), false)
  // channels and live streams keep their grid: not a series without markers
  assert.equal(singleSeasonOf({ ...orilla, channel_meta: { handle: '@x' } }, null), false)
  assert.equal(singleSeasonOf({ ...orilla, live: true }, null), false)
  // no episodes, no season row: a movie card stays a movie card
  assert.equal(singleSeasonOf({ title: 'Nosferatu' }, null), false)
})
