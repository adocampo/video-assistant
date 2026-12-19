// The generic plugin ficha: the query a row carries to /plugin-ficha, the
// item the route paints from it, and the live/VOD split the hot swap rides on.
import test from 'node:test'
import assert from 'node:assert/strict'
import { fichaQuery, fichaItem, isLiveTarget, fichaActions } from '../src/lib/pluginficha.js'

test('fichaQuery carries the row fields the card needs', () => {
  const q = fichaQuery({ ref: 'yt:abc', title: 'Un tráiler',
                         poster: 'https://i/x.jpg', duration_ms: 125000,
                         channel: 'Cine Caníbal' })
  assert.deepEqual(q, { ref: 'yt:abc', title: 'Un tráiler',
                        poster: 'https://i/x.jpg', dur: '125',
                        channel: 'Cine Caníbal' })
})

test('fichaQuery: seconds pass as seconds, live rides along, empties stay out', () => {
  assert.deepEqual(fichaQuery({ ref: 'r', title: 'La 1', live: true,
                                duration: 60 }),
                   { ref: 'r', title: 'La 1', dur: '60', live: '1' })
  assert.deepEqual(fichaQuery({ ref: 'r' }), { ref: 'r' })
  // a zero or bogus duration doesn't pollute the query
  assert.equal(fichaQuery({ ref: 'r', duration_ms: 0 }).dur, undefined)
  assert.equal(fichaQuery({ ref: 'r', duration: 'nope' }).dur, undefined)
  // the program name stands in when there is no channel
  assert.equal(fichaQuery({ ref: 'r', program: 'Informe' }).channel, 'Informe')
})

test('fichaItem roundtrips what fichaQuery sent', () => {
  const it = fichaItem(fichaQuery({ ref: 'yt:abc', title: 'T',
                                    poster: 'p', duration_ms: 125000,
                                    channel: 'C', live: true }))
  assert.deepEqual(it, { ref: 'yt:abc', title: 'T', poster: 'p',
                         duration_ms: 125000, channel: 'C', live: true })
})

test('fichaItem on a bare link is just the ref (detail() is all there is)', () => {
  assert.deepEqual(fichaItem({ ref: 'yt:abc' }), { ref: 'yt:abc' })
  assert.deepEqual(fichaItem({}), { ref: '' })
})

test('isLiveTarget: only plugin targets, live flag or a DVR window decide', () => {
  assert.equal(isLiveTarget({ kind: 'plugin', live: 1 }, 0), true)
  assert.equal(isLiveTarget({ kind: 'plugin' }, 7200), true)   // old ctx + DVR
  assert.equal(isLiveTarget({ kind: 'plugin' }, 0), false)     // VOD file
  assert.equal(isLiveTarget({ kind: 'plugin', live: 1 }, 0), true)
  assert.equal(isLiveTarget({ kind: 'plex' }, 600), false)     // VOD semantics
  assert.equal(isLiveTarget(null, 0), false)
})

// ── the channel door and the media block (owner, 18-dic) ─────────────────────

import { channelLinkOf, mediaRowsOf, resumeStartOf } from '../src/lib/pluginficha.js'

test('channelLinkOf: a ref makes the name a door, its absence never', () => {
  assert.deepEqual(channelLinkOf({ channel_ref: 'ch:UC1', channel_name: 'Maxinomics' }),
                   { ref: 'ch:UC1', name: 'Maxinomics' })
  // no channel_name: the plain channel name rides the link
  assert.deepEqual(channelLinkOf({ channel_ref: 'ch:UC1', channel: 'Maxinomics' }),
                   { ref: 'ch:UC1', name: 'Maxinomics' })
  // name without ref: text, not a dead link
  assert.equal(channelLinkOf({ channel: 'Maxinomics' }), null)
  // ref without any name: nothing to paint, nothing to link
  assert.equal(channelLinkOf({ channel_ref: 'ch:UC1' }), null)
  assert.equal(channelLinkOf({}), null)
  assert.equal(channelLinkOf(null), null)
  // whitespace-only is absence, not a link to nowhere
  assert.equal(channelLinkOf({ channel_ref: '  ', channel_name: 'X' }), null)
})

test('mediaRowsOf: only what the plugin announced, in order', () => {
  const rows = mediaRowsOf({
    duration_ms: 125000,
    qualities: [{ q: 144 }, { q: 720, label: '720p' }],
    audio: [{ name: 'Español' }, { language: 'en' }],
    subtitles: [{ language: 'es' }],
    director: 'Alán Barroso',
  }, { providerName: 'YouTube' })
  assert.deepEqual(rows, [
    { k: 'viaSource', v: 'YouTube' },
    { k: 'duration', v: '2m' },
    { k: 'quality', v: '144–720p' },
    { k: 'audio', v: 'Español · en' },
    { k: 'subtitles', v: 'es' },
    { k: 'director', v: 'Alán Barroso' },
  ])
})

test('mediaRowsOf: a bare card answers empty — the section hides, no theatre', () => {
  assert.deepEqual(mediaRowsOf({}), [])
  assert.deepEqual(mediaRowsOf({ title: 'solo título' }, {}), [])
  // junk in the ladder or the tracks paints nothing
  assert.deepEqual(mediaRowsOf({ qualities: [{ q: 'nope' }, null],
                                 audio: [{}], subtitles: 'basura' }), [])
  // one step names itself; no range for a single rung
  assert.deepEqual(mediaRowsOf({ qualities: [{ q: 360 }] }),
                   [{ k: 'quality', v: '360p' }])
})

test('mediaRowsOf: the file facts ride the section, each key on its row', () => {
  const rows = mediaRowsOf({
    duration_ms: 1182000,
    qualities: [{ q: 144 }, { q: 720 }],
    file: { duration: 1182, resolutions: [720, 480, 144], video_codec: 'H.264',
            audio_codec: 'AAC', container: 'hls', size_mb: 143.6 },
  }, { providerName: 'YouTube' })
  assert.deepEqual(rows, [
    { k: 'viaSource', v: 'YouTube' },
    { k: 'duration', v: '19m' },
    { k: 'quality', v: '144–720p' },
    { k: 'videoCodec', v: 'H.264' },
    { k: 'audioCodec', v: 'AAC' },
    { k: 'container', v: 'HLS' },
    { k: 'size', v: '144 MB' },
  ])
})

test('mediaRowsOf: a live file says what it is and nothing more', () => {
  // a live HLS announces live + container: honest and short, no invented size
  assert.deepEqual(mediaRowsOf({ file: { live: true, container: 'hls' } }),
                   [{ k: 'container', v: 'HLS' }])
  // no ladder but the file knows its resolutions: they answer the quality row
  assert.deepEqual(mediaRowsOf({ file: { resolutions: [720, 240] } }),
                   [{ k: 'quality', v: '240–720p' }])
  // a card without duration_ms: the file's own seconds fill the row
  assert.deepEqual(mediaRowsOf({ file: { duration: 90 } }),
                   [{ k: 'duration', v: '1m' }])
  // big files speak GB, and a file that isn't a dict is silence
  assert.deepEqual(mediaRowsOf({ file: { size_mb: 2560 } }),
                   [{ k: 'size', v: '2,5 GB' }])
  assert.deepEqual(mediaRowsOf({ file: 'basura' }), [])
})

// El resume del play de plugin (contrato «Continuar viendo»): la marca que
// traía la fila y la que la ficha injerta del libro de VA son dos fuentes de
// la misma verdad — la mayor manda. Un directo nunca reanuda: su start=
// cuenta segundos hacia atrás desde el borde, otro animal.
test('resumeStartOf: la mayor entre la fila y la ficha; sin marca, cero', () => {
  assert.equal(resumeStartOf({ resume_seconds: 311 }, null), 311)
  assert.equal(resumeStartOf(null, { resume_seconds: 500 }), 500)
  assert.equal(resumeStartOf({ resume_seconds: 311 }, { resume_seconds: 500 }), 500)
  assert.equal(resumeStartOf({ resume_seconds: 600 }, { resume_seconds: 500 }), 600)
  assert.equal(resumeStartOf({}, {}), 0)
  assert.equal(resumeStartOf(null, null), 0)
})

test('resumeStartOf: un directo jamas reanuda (el start live es otra cuenta)', () => {
  assert.equal(resumeStartOf({ live: true, resume_seconds: 300 }, null), 0)
  assert.equal(resumeStartOf({ resume_seconds: 300 }, { live: true }), 0)
})

test('fichaQuery/fichaItem: el resume viaja en la query y vuelve entero', () => {
  const q = fichaQuery({ ref: 'yt:a', title: 'A', progress_pct: 42,
                         resume_seconds: 311 })
  assert.equal(q.pct, '42')
  assert.equal(q.rs, '311')
  const it = fichaItem(q)
  assert.equal(it.progress_pct, 42)
  assert.equal(it.resume_seconds, 311)
  // sin marca no viaja nada: la query queda como siempre
  const q2 = fichaQuery({ ref: 'yt:b', title: 'B' })
  assert.ok(!('pct' in q2) && !('rs' in q2))
  assert.ok(!('progress_pct' in fichaItem(q2)))
})

// --- the apartado context rides with the card (owner, 19-dic): the ficha
// wears the row actions the section declared, and a pasted link paints the
// same card with the same actions -------------------------------------------

test('fichaQuery: the section context travels with the row (sec + mut)', () => {
  const ctx = { section: 'sugeridos',
                mutations: [{ action: 'like', label: 'Me gusta' },
                            { action: 'watchlater', label: 'Añadir a Ver más tarde',
                              icon: 'mdi-clock-plus-outline' }] }
  const q = fichaQuery({ ref: 'yt:1', title: 'V' }, ctx)
  assert.equal(q.sec, 'sugeridos')
  assert.deepEqual(JSON.parse(q.mut),
                   [{ action: 'like', label: 'Me gusta' },
                    { action: 'watchlater', label: 'Añadir a Ver más tarde',
                      icon: 'mdi-clock-plus-outline' }])
})

test('fichaQuery: no section, no actions, no extra query keys', () => {
  assert.deepEqual(fichaQuery({ ref: 'r' }, null), { ref: 'r' })
  assert.deepEqual(fichaQuery({ ref: 'r' }, { section: 'x', mutations: [] }),
                   { ref: 'r' })
  assert.deepEqual(fichaQuery({ ref: 'r' }, { mutations: [{ action: 'like' }] }),
                   { ref: 'r' })   // actions without an apartado: nothing to POST
})

test('fichaActions roundtrips what fichaQuery sent', () => {
  const q = fichaQuery({ ref: 'yt:1' },
    { section: 'historial', mutations: [{ action: 'remove', label: 'Quitar',
                                          confirm: '¿Seguro?', kind: 'remove' }] })
  assert.deepEqual(fichaActions(q),
    { section: 'historial',
      mutations: [{ action: 'remove', label: 'Quitar', confirm: '¿Seguro?',
                    kind: 'remove' }] })
})

test('fichaActions: junk stays out — the card is an honest ficha without actions', () => {
  assert.equal(fichaActions({}), null)
  assert.equal(fichaActions({ sec: 'a' }), null)                 // no mut
  assert.equal(fichaActions({ sec: 'a', mut: 'not json' }), null)
  assert.equal(fichaActions({ sec: 'a', mut: '[]' }), null)
  assert.equal(fichaActions({ sec: 'a', mut: '[{"label":"sin action"}]' }), null)
  // actions without an apartado to POST them to: nothing
  assert.equal(fichaActions({ mut: '[{"action":"like"}]' }), null)
})
