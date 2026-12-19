// The series shape of a plugin card (seasons.js): the contract stays
// episodes[] + episodes_more — the house reads the season markers and
// dresses the flat list as a season list. What the data doesn't say is
// never invented: no markers, no seasons (the flat grid stays).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { seasonNumbers, isSeasonCard, episodesOfSeason, seasonPage,
         epRowFrom } from '../src/lib/seasons.js'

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
