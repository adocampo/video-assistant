// The TMDB date formatter at each precision — plain node:test, this project
// carries no frontend test runner and a dependency just for this would be
// silly. Run with: npm test (from web/).
import test from 'node:test'
import assert from 'node:assert/strict'
import { tmdbDate } from '../src/lib/dates.js'

test('full date, localized', () => {
  assert.equal(tmdbDate('2027-03-16', 'es'), '16 de marzo de 2027')
  assert.equal(tmdbDate('2027-03-16', 'en'), 'March 16, 2027')
  assert.equal(tmdbDate('2021-09-15', 'es'), '15 de septiembre de 2021')
})

test('month and year when the day never arrives', () => {
  assert.equal(tmdbDate('2027-03', 'es'), 'marzo de 2027')
  assert.equal(tmdbDate('2027-03', 'en'), 'March 2027')
})

test('a year disguised as January 1st stays a year', () => {
  // TMDB's habit: a year it couldn't refine arrives as 01-01 — the label
  // must not invent a New Year's premiere
  assert.equal(tmdbDate('2027-01-01', 'es'), '2027')
  assert.equal(tmdbDate('2027-01-01', 'en'), '2027')
  assert.equal(tmdbDate('2027', 'es'), '2027')
  // a real January date (day known, not the 1st) keeps its precision...
  assert.equal(tmdbDate('2027-01-16', 'es'), '16 de enero de 2027')
  // ...and a January that stops at the month is still a month
  assert.equal(tmdbDate('2027-01', 'es'), 'enero de 2027')
})

test('garbage and impossible months degrade honestly', () => {
  assert.equal(tmdbDate('', 'es'), '')
  assert.equal(tmdbDate(null, 'es'), '')
  assert.equal(tmdbDate(undefined, 'en'), '')
  assert.equal(tmdbDate('2027-13-01', 'es'), '2027')
  assert.equal(tmdbDate('rodada en 2027', 'es'), '')
})
