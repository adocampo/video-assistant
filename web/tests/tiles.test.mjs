// El tile único que visten todas las rejillas de plugin (grid de canal,
// secciones del hub, fichas de lista): sub-línea «canal · fecha · vistas»,
// cada parte solo cuando el plugin la anuncia. Nada se inventa: una fila sin
// fecha no pinta fecha, y la basura no pinta (la misma regla del canal).
import test from 'node:test'
import assert from 'node:assert/strict'
import { tileFrom } from '../src/lib/tiles.js'

const NOW = new Date(2026, 11, 17, 12, 0, 0).getTime()
const FMT = { locale: 'es', now: NOW, dayBefore: 'antes de ayer',
             viewsLabel: (n) => `${n} vistas` }

test('una fila completa lleva canal · fecha · vistas', () => {
  const it = tileFrom({ ref: 'yt:1', title: 'V1', channel: 'El Canal',
                        upload_date: '20261214', view_count: 12000 }, FMT)
  // Intl's compact form wears a no-break space («12 mil»): the test reads it plain
  assert.equal(it.sub.replace(/\u00a0/g, ' '), 'El Canal · hace 3 días · 12 mil vistas')
  assert.equal(it.key, 'yt:1')
  assert.equal(it.title, 'V1')
})

test('sin fecha no se inventa: la sub-línea sigue con lo que hay', () => {
  const it = tileFrom({ ref: 'yt:2', title: 'V2', channel: 'C',
                        view_count: 500 }, FMT)
  assert.equal(it.sub, 'C · 500 vistas')
})

test('fecha basura no pinta; sin canal ni vistas la sub-línea calla', () => {
  assert.equal(tileFrom({ ref: 'x', title: 'X', upload_date: 'el martes' }, FMT).sub, '')
  assert.equal(tileFrom({ ref: 'x', title: 'X', upload_date: '' }, FMT).sub, '')
  assert.equal(tileFrom({ ref: 'x', title: 'X', view_count: 0 }, FMT).sub, '')
})

test('el programa hace de canal cuando no hay canal (filas de programa)', () => {
  const it = tileFrom({ ref: 'p:1', title: 'P', program: 'Informe Semanal',
                        upload_date: '20261216' }, FMT)
  assert.equal(it.sub, 'Informe Semanal · ayer')
})

test('duraciones: duration_ms manda, duration en segundos se convierte', () => {
  assert.equal(tileFrom({ ref: 'a', duration_ms: 90000 }, FMT).duration_ms, 90000)
  assert.equal(tileFrom({ ref: 'b', duration: 90 }, FMT).duration_ms, 90000)
  assert.equal(tileFrom({ ref: 'c' }, FMT).duration_ms, 0)
  assert.equal(tileFrom({ ref: 'd', duration_ms: 'basura', duration: '45' }, FMT).duration_ms, 45000)
})

test('las marcas viajan: live, audio_only, y el item opaco intacto en raw', () => {
  const raw = { ref: 'yt:3', title: 'V3', live: true, audio_only: true, poster: 'p.jpg' }
  const it = tileFrom(raw, FMT)
  assert.equal(it.live, true)
  assert.equal(it.audio_only, true)
  assert.equal(it.poster, 'p.jpg')
  assert.equal(it.raw, raw)
})

test('sin título el ref hace de título: nunca un hueco vacío', () => {
  assert.equal(tileFrom({ ref: 'yt:4' }, FMT).title, 'yt:4')
})

// Las claves estables de la rejilla que puede perder una fila en vivo
// («Dejar de seguir» en Suscripciones): la identidad es el ref, nunca el
// índice — con el índice en la clave, borrar una fila renombraba todas las
// siguientes y el grid remontaba los tiles en vez de deslizarlos al hueco.
import { uniqueTileKeys } from '../src/lib/tiles.js'

test('uniqueTileKeys: la identidad es el ref, no el índice', () => {
  const items = [{ ref: 'ch:A' }, { ref: 'ch:B' }, { ref: 'ch:C' }]
  assert.deepEqual(uniqueTileKeys(items), ['ch:A', 'ch:B', 'ch:C'])
  // la prueba de la casa: quitada una fila, las que quedan conservan SU clave
  assert.deepEqual(uniqueTileKeys([{ ref: 'ch:A' }, { ref: 'ch:C' }]),
                   ['ch:A', 'ch:C'])
})

test('uniqueTileKeys: un ref repetido se apellida desde la segunda aparición', () => {
  const items = [{ ref: 'ch:A' }, { ref: 'ch:A' }, { ref: 'ch:A' }, { ref: 'ch:B' }]
  assert.deepEqual(uniqueTileKeys(items),
                   ['ch:A', 'ch:A#2', 'ch:A#3', 'ch:B'])
  // la primera clave es el ref pelado siempre: borrar gemelos no renombra a los demás
  assert.deepEqual(uniqueTileKeys([{ ref: 'ch:A' }, { ref: 'ch:A' }]),
                   ['ch:A', 'ch:A#2'])
})

test('uniqueTileKeys: sin ref manda el título; nada de claves vacías en cadena', () => {
  assert.deepEqual(uniqueTileKeys([{ title: 'Uno' }, { ref: '', title: 'Dos' }]),
                   ['Uno', 'Dos'])
  assert.deepEqual(uniqueTileKeys([]), [])
  assert.deepEqual(uniqueTileKeys(undefined), [])
})

// La marca de reanudación (el contrato «Continuar viendo»): progress_pct
// pinta la barrita del tile y resume_seconds es donde arranca el Play. El
// core ya manda la verdad fusionada (lo del proveedor vs. lo visto aquí);
// el tile se limita a consumirla. Sin marca, sin barra: nada se inventa.
test('progress_pct llega como fracción y resume_seconds tal cual', () => {
  const it = tileFrom({ ref: 'yt:a', title: 'A', progress_pct: 42,
                        resume_seconds: 311 }, FMT)
  assert.equal(it.progress, 0.42)
  assert.equal(it.resume_seconds, 311)
})

test('sin marca no hay barra ni resume; la basura tampoco la pinta', () => {
  const it = tileFrom({ ref: 'yt:b', title: 'B' }, FMT)
  assert.equal(it.progress, 0)
  assert.equal(it.resume_seconds, 0)
  for (const junk of [{}, { progress_pct: 'media' }, { progress_pct: -5 },
                      { progress_pct: 0 }, { resume_seconds: -3 }]) {
    const t = tileFrom({ ref: 'x', title: 'X', ...junk }, FMT)
    assert.equal(t.progress, 0)
    assert.equal(t.resume_seconds, 0)
  }
})

test('el percent se recorta al rango: 0..100, ni un pelo más', () => {
  assert.equal(tileFrom({ ref: 'x', title: 'X', progress_pct: 150 }, FMT).progress, 1)
  assert.equal(tileFrom({ ref: 'x', title: 'X', progress_pct: 100 }, FMT).progress, 1)
})
