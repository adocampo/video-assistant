// La lógica pura del reproductor embebido (página /player/demo): la misma
// muestra y configuración que el demo del renderer de techo5-webplayer, y
// los mensajes honestos para cada fallo. Sin DOM ni Shaka: node la prueba tal.
import test from 'node:test'
import assert from 'node:assert/strict'
import { DEMO, demoConfig, describeError, pageMode, selectDemoSubtitles,
         launchIdOf, flowPaths, createFlowState, beat, grewFrames, frameInfo,
         HEARTBEAT_MS, APPROVE_POLL_MS }
  from '../src/embedded/player-core.js'

test('DEMO: la muestra pública exacta del renderer demo (angel-one + proxy.uat)', () => {
  assert.equal(DEMO.mpd,
    'https://storage.googleapis.com/shaka-demo-assets/angel-one-widevine/dash.mpd')
  assert.equal(DEMO.license, 'https://proxy.uat.widevine.com/proxy')
  assert.equal(DEMO.keySystem, 'com.widevine.alpha')
})

test('demoConfig: tope 360p hasta 960px de ancho, 480p por encima', () => {
  assert.equal(demoConfig(960).restrictions.maxHeight, 360)
  assert.equal(demoConfig(480).restrictions.minHeight, 360)
  assert.equal(demoConfig(961).restrictions.maxHeight, 480)
  assert.equal(demoConfig(1920).restrictions.maxHeight, 480)
})

test('demoConfig: H.264 + AAC, buffers pequeños y licencia en el server del keySystem', () => {
  const c = demoConfig(800)
  assert.deepEqual(c.preferredVideoCodecs, ['avc1'])
  assert.deepEqual(c.preferredAudioCodecs, ['mp4a'])
  assert.deepEqual(c.streaming, { bufferingGoal: 8, rebufferingGoal: 2, bufferBehind: 6 })
  assert.equal(c.drm.servers['com.widevine.alpha'], DEMO.license)
})

test('describeError: play() rechazado pide un toque, no es un error', () => {
  const d = describeError({ name: 'NotAllowedError' })
  assert.equal(d.kind, 'gesture')
  assert.match(d.text, /tap/i)
})

test('describeError: sin CDM se dice por su nombre (6001/6002)', () => {
  for (const code of [6001, 6002]) {
    const d = describeError({ code })
    assert.equal(d.kind, 'cdm')
    assert.match(d.text, /widevine/i)
  }
})

test('describeError: licencia y red tienen su propio mensaje con código', () => {
  assert.equal(describeError({ code: 4008 }).kind, 'license')
  assert.equal(describeError({ code: 6007 }).kind, 'license')
  assert.match(describeError({ code: 4008 }).text, /4008/)
  assert.equal(describeError({ code: 1002 }).kind, 'network')
  assert.equal(describeError({ code: 3001 }).kind, 'network')
})

test('describeError: lo desconocido no se disfraza', () => {
  assert.equal(describeError({}).kind, 'fatal')
  assert.equal(describeError(undefined).kind, 'fatal')
  assert.match(describeError({ code: 9999 }).text, /9999/)
})

test('pageMode: solo /player/demo es demo; /player/r/{id} es launch', () => {
  assert.equal(pageMode('/player/demo'), 'demo')
  assert.equal(pageMode('/player/r/abc123'), 'launch')
  assert.equal(pageMode('/player/r/'), 'unknown')
  assert.equal(pageMode('/player/r/a/b'), 'unknown')
  assert.equal(pageMode('/player/anything'), 'unknown')
  assert.equal(pageMode('/movies'), 'unknown')
})

// The demo asset carries WebVTT subtitles (en, el, fr, pt-BR): the page
// picks the English ones right after load, like the renderer demo does
// (W commit c5962ef). Shaka 5 has no text-visibility API: a selected text
// track is the rendered one.
function fakePlayer(tracks) {
  return {
    tracks,
    selected: null,
    getTextTracks() { return this.tracks },
    selectTextTrack(t) { this.selected = t },
  }
}

test('selectDemoSubtitles: picks the English track after load', () => {
  const en = { language: 'en' }
  const p = fakePlayer([{ language: 'es' }, en, { language: 'fr' }])
  selectDemoSubtitles(p)
  assert.equal(p.selected, en)
})

test('selectDemoSubtitles: en-US and friends count as English', () => {
  const en = { language: 'en-US' }
  const p = fakePlayer([{ language: 'es' }, en])
  selectDemoSubtitles(p)
  assert.equal(p.selected, en)
})

test('selectDemoSubtitles: no English track is a no-op (pages without subs unaffected)', () => {
  const p = fakePlayer([{ language: 'es' }, { language: 'fr' }])
  selectDemoSubtitles(p)
  assert.equal(p.selected, null)
})

test('selectDemoSubtitles: a broken/absent track list never throws', () => {
  const p = { getTextTracks() { return undefined }, selectTextTrack() { throw new Error('nope') } }
  selectDemoSubtitles(p)   // must not raise
})

// --- launch mode (§V4): the id, the API paths, the telemetry state machine ---

test('launchIdOf: solo /player/r/{id} da id; el resto, vacío', () => {
  assert.equal(launchIdOf('/player/r/abc-123'), 'abc-123')
  assert.equal(launchIdOf('/player/demo'), '')
  assert.equal(launchIdOf('/player/r/'), '')
  assert.equal(launchIdOf('/player/r/a/b'), '')
  assert.equal(launchIdOf('/movies'), '')
})

test('flowPaths: las seis rutas del flujo, same-origin', () => {
  const p = flowPaths('LID')
  assert.equal(p.claim, '/api/webplayer/LID/claim')
  assert.equal(p.state, '/api/webplayer/LID/state')
  assert.equal(p.start, '/api/webplayer/LID/start')
  assert.equal(p.events, '/api/webplayer/LID/events')
  assert.equal(p.end, '/api/webplayer/LID/end')
  assert.equal(p.eme, '/api/webplayer/LID/eme')
})

test('beat: secuencia monótona y NINGÚN timestamp del cliente', () => {
  // §V4.3 clock-skew resistance: el servidor manda; el página nunca envía
  // su reloj. Un beat solo lleva seq + state (+ extras declarados).
  const st = createFlowState()
  const b1 = beat(st, 'playing', { position: 5 })
  const b2 = beat(st, 'paused', { position: 6 })
  assert.deepEqual(b1, { seq: 1, state: 'playing', position: 5 })
  assert.deepEqual(b2, { seq: 2, state: 'paused', position: 6 })
  assert.equal('ts' in b1, false)
  assert.equal('timestamp' in b2, false)
  assert.equal('now' in b2, false)
})

test('grewFrames: solo un conteo que CRECE es un fotograma', () => {
  assert.equal(grewFrames(-1, 0), true)    // primer frame presentado
  assert.equal(grewFrames(5, 6), true)
  assert.equal(grewFrames(5, 5), false)    // congelado: no hay beat
  assert.equal(grewFrames(5, 4), false)    // retroceso: no hay beat
  assert.equal(grewFrames(5, NaN), false)
  assert.equal(grewFrames(5, undefined), false)
})

test('frameInfo: el primer frame se marca una sola vez y la posición es segundos', () => {
  const st = createFlowState()
  const a = frameInfo(st, 1, 12.4)
  assert.equal(a.first, true)              // abre la sesión única
  assert.equal(a.position, 12)             // redondeado, nunca el conteo
  const b = frameInfo(st, 2, 13.0)
  assert.equal(b.first, false)             // ya hay sesión
  assert.equal(b.position, 13)
  const c = frameInfo(st, 2, 13.0)
  assert.equal(c.first, false)             // sin crecimiento: ni primer frame
})

test('frameInfo: posición negativa o basura nunca viaja', () => {
  const st = createFlowState()
  const a = frameInfo(st, 1, -5)
  assert.equal(a.position, 0)
  const b = frameInfo(st, 2, 'nope')
  assert.equal(b.position, 0)
})

test('los tiempos del contrato §5 son los del flujo', () => {
  assert.equal(HEARTBEAT_MS, 10000)        // reporte cada 10 s (aunque pausado)
  assert.equal(APPROVE_POLL_MS, 2000)      // espera de aprobación: cortés
})
