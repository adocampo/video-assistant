// La ficha de canal: la declaración channel_meta saneada, los contadores
// compactos y la fecha de subida relativa que pinta la rejilla.
import test from 'node:test'
import assert from 'node:assert/strict'
import { channelMeta, compactCount, uploadLabel } from '../src/lib/channel.js'

test('channelMeta: sanitized, or null — the core never guesses a channel', () => {
  assert.deepEqual(
    channelMeta({ channel_meta: { avatar: 'http://a', handle: '@canal',
                                  subscribers: '1930000', videos: 4200,
                                  description: 'oficial' } }),
    { avatar: 'http://a', handle: '@canal', subscribers: 1930000,
      videos: 4200, description: 'oficial' })
  // partial meta stands with what it has
  assert.deepEqual(channelMeta({ channel_meta: { handle: '@x' } }),
                   { handle: '@x' })
  // junk counts ride off; an empty or bogus declaration is no declaration
  assert.deepEqual(channelMeta({ channel_meta: { handle: '@x', subscribers: 'no' } }),
                   { handle: '@x' })
  assert.equal(channelMeta({}), null)
  assert.equal(channelMeta({ channel_meta: {} }), null)
  assert.equal(channelMeta({ channel_meta: 'canal yo' }), null)
  assert.equal(channelMeta({ channel_meta: [1, 2] }), null)
})

test('compactCount: locale-compact counts, junk stays empty', () => {
  // the locale keeps its no-break space between figure and unit
  assert.equal(compactCount(1930000, 'es'), '1,9\u00a0M')
  assert.equal(compactCount(4200, 'en'), '4.2K')
  assert.equal(compactCount(0, 'es'), '')
  assert.equal(compactCount('nope', 'es'), '')
})

test('uploadLabel: relative up to a year, a date beyond it, junk empty', () => {
  const now = new Date(2026, 11, 16, 12).getTime()   // 2026-12-16
  const d = (s) => new Date(+s.slice(0, 4), +s.slice(4, 6) - 1,
                            +s.slice(6, 8), 12)
  const es = new Intl.RelativeTimeFormat('es', { numeric: 'auto' })
  assert.equal(uploadLabel('20261211', 'es', now), es.format(-5, 'day'))
  assert.equal(uploadLabel('20261201', 'es', now), es.format(-2, 'week'))
  assert.equal(uploadLabel('20260916', 'es', now), es.format(-3, 'month'))
  // beyond a year: an ordinary date
  assert.equal(uploadLabel('20240101', 'es', now), d('20240101')
    .toLocaleDateString('es'))
  // future dates don't claim «in N days»: they show the date
  assert.equal(uploadLabel('20270101', 'es', now), d('20270101')
    .toLocaleDateString('es'))
  assert.equal(uploadLabel('', 'es', now), '')
  assert.equal(uploadLabel('2026-12-11', 'es', now), '')
  assert.equal(uploadLabel('20261345', 'es', now), '')
})
