// La ficha de canal: la declaración channel_meta saneada, los contadores
// compactos y la fecha de subida que pinta la rejilla — la escalera de
// YouTube: minutos y horas mientras dura el hoy, «ayer», «antes de ayer»,
// días hasta la semana, semanas hasta el mes, y fecha absoluta después.
import test from 'node:test'
import assert from 'node:assert/strict'
import { channelMeta, compactCount, parseUpload, uploadLabel } from '../src/lib/channel.js'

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

test('parseUpload: the shapes a plugin sends, and nothing else', () => {
  assert.equal(parseUpload('20261210').d.getTime(),
               new Date(2026, 11, 10).getTime())
  assert.equal(parseUpload('20261210').dayOnly, true)
  assert.equal(parseUpload('20261210183000').dayOnly, false)
  assert.equal(parseUpload('2026-12-10').dayOnly, true)
  assert.equal(parseUpload('2026-12-10T18:30').d.getHours(), 18)
  assert.equal(parseUpload('2026-12-10T18:30:15Z').d.getTime(),
               Date.UTC(2026, 11, 10, 18, 30, 15))
  assert.equal(parseUpload(1765000000).d.getTime(), 1765000000 * 1000)   // epoch s
  assert.equal(parseUpload(1765000000000).d.getTime(), 1765000000000)    // epoch ms
  // junk is junk: no date, no crash
  for (const junk of ['', 'nope', '20261345', '2026-13-01', '12/03/2024',
                      '202612', '0', -5, null, undefined])
    assert.equal(parseUpload(junk), null, `expected null for ${junk}`)
})

test('uploadLabel: the YouTube ladder — relative up to a month, absolute after', () => {
  const now = new Date(2026, 11, 16, 12).getTime()   // 2026-12-16 12:00 local
  const rtf = new Intl.RelativeTimeFormat('es', { numeric: 'auto' })
  const num = new Intl.RelativeTimeFormat('es', { numeric: 'always' })
  const abs = (d) => new Intl.DateTimeFormat('es',
    { day: 'numeric', month: 'long', year: 'numeric' }).format(d)
  // timestamps carry minutes and hours; day-only shapes never fake them
  assert.equal(uploadLabel('2026-12-16T11:55', 'es', now), num.format(-5, 'minute'))
  assert.equal(uploadLabel('2026-12-16T09:00', 'es', now), num.format(-3, 'hour'))
  assert.equal(uploadLabel('20261216115500', 'es', now), num.format(-5, 'minute'))
  assert.equal(uploadLabel(Math.floor(now / 1000) - 7200, 'es', now),
               num.format(-2, 'hour'))
  // the day ladder: hoy, ayer, antes de ayer, days, weeks
  assert.equal(uploadLabel('20261216', 'es', now), rtf.format(0, 'day'))
  assert.equal(uploadLabel('20261215', 'es', now), rtf.format(-1, 'day'))
  assert.equal(uploadLabel('20261214', 'es', now, 'antes de ayer'), 'antes de ayer')
  assert.equal(uploadLabel('20261214', 'es', now), rtf.format(-2, 'day'))
  assert.equal(uploadLabel('20261213', 'es', now), rtf.format(-3, 'day'))
  assert.equal(uploadLabel('20261210', 'es', now), rtf.format(-6, 'day'))
  assert.equal(uploadLabel('20261201', 'es', now), num.format(-2, 'week'))
  assert.equal(uploadLabel('20261117', 'es', now), num.format(-4, 'week'))
  // «hace 1 semana», not «la semana pasada»: the grid counts like YouTube
  assert.equal(uploadLabel('20261208', 'es', now), 'hace 1 semana')
  // past a month the ladder ends and the absolute date stands — where
  // YouTube itself switches («12 de marzo de 2024», not «hace 9 meses»)
  assert.equal(uploadLabel('20261115', 'es', now), abs(new Date(2026, 10, 15)))
  assert.equal(uploadLabel('20240312', 'es', now), abs(new Date(2024, 2, 12)))
  assert.equal(uploadLabel('2024-03-12T18:30:00Z', 'es', now),
               abs(new Date(Date.UTC(2024, 2, 12, 18, 30))))
  // future dates don't claim «in N days»: they show the date
  assert.equal(uploadLabel('20270101', 'es', now), abs(new Date(2027, 0, 1)))
  // no date, no label: the tile paints no gap and invents nothing
  assert.equal(uploadLabel('', 'es', now), '')
  assert.equal(uploadLabel(undefined, 'es', now), '')
  assert.equal(uploadLabel('2026-12-11', 'en', now) !== '', true)  // ISO parses now
  assert.equal(uploadLabel('nope', 'es', now), '')
})
