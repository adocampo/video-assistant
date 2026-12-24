// La lógica pura del reproductor embebido (página /player/demo): la misma
// muestra y configuración que el demo del renderer de techo5-webplayer, y
// los mensajes honestos para cada fallo. Sin DOM ni Shaka: node la prueba tal.
import test from 'node:test'
import assert from 'node:assert/strict'
import { DEMO, demoConfig, describeError, pageMode, selectDemoSubtitles,
         launchIdOf, flowPaths, createFlowState, beat, grewFrames, frameInfo,
         HEARTBEAT_MS, CONTROL_POLL_MS, reportPosition, seekTarget, pickTrack,
         applyCommand }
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

test('flowPaths: las rutas del flujo, same-origin (V5 añade controls)', () => {
  const p = flowPaths('LID')
  assert.equal(p.claim, '/api/webplayer/LID/claim')
  assert.equal(p.state, '/api/webplayer/LID/state')
  assert.equal(p.start, '/api/webplayer/LID/start')
  assert.equal(p.events, '/api/webplayer/LID/events')
  assert.equal(p.end, '/api/webplayer/LID/end')
  assert.equal(p.eme, '/api/webplayer/LID/eme')
  assert.equal(p.controls, '/api/webplayer/LID/controls')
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
  assert.equal(CONTROL_POLL_MS, 2000)      // el seek del usuario aterriza en ~1 s
})

// --- V5: controles remotos en esta instancia -------------------------------------
// El player falso habla EXACTAMENTE la forma que emite el backend
// (tests/test_webplayer_v5.py la fija): {id, kind: 'seek', position} y
// {id, kind: 'audio'|'subs', track}. Y el Shaka falso habla la API real de
// Shaka 5: seekRange() es método, selectAudioTrack/selectTextTrack reciben
// el OBJETO pista (no el id) y selectTextTrack(null) apaga los subtítulos.
// Ningún mock inventa la forma.

const ctlPlayer = (o = {}) => ({
  seeks: [], audioSel: [], textSel: [],
  seekRange: () => o.seekRange,
  isLive: () => !!o.live,
  seek(t) { this.seeks.push(t) },
  getAudioTracks: () => o.audio || [],
  getTextTracks: () => o.text || [],
  selectAudioTrack(t) { this.audioSel.push(t.id) },
  selectTextTrack(t) { this.textSel.push(t === null ? 'off' : t.id) },
})

test('reportPosition: VOD es el reloj del vídeo redondeado', () => {
  assert.equal(reportPosition({ currentTime: 12.4 }, {}), 12)
  assert.equal(reportPosition({ currentTime: -3 }, {}), 0)
  assert.equal(reportPosition({}, {}), 0)
})

test('reportPosition: en directo (DVR) es la posición DENTRO de la ventana', () => {
  // Shaka monta el directo sobre la timeline de presentación: el currentTime
  // bruto es un número enorme sin sentido; la barra y el watch quieren la
  // posición relativa al inicio de la ventana.
  const p = ctlPlayer({ live: true, seekRange: { start: 1000, end: 1600 } })
  assert.equal(reportPosition({ currentTime: 1030.6 }, p), 31)
  // sin ventana conocida (todavía no carga) viaja el reloj crudo: honesto
  assert.equal(reportPosition({ currentTime: 42 }, ctlPlayer({ live: true })), 42)
})

test('seekTarget: VOD confía en la petición, acotada a la ventana', () => {
  const p = ctlPlayer({ seekRange: { start: 0, end: 3600 } })
  assert.equal(seekTarget(p, 120), 120)
  assert.equal(seekTarget(p, 99999), 3600)   // nunca más allá del final
  assert.equal(seekTarget(ctlPlayer(), 120), 120)  // sin ventana: la petición
})

test('seekTarget: en directo mapea al interior de la ventana de Shaka', () => {
  const p = ctlPlayer({ live: true, seekRange: { start: 1000, end: 1600 } })
  assert.equal(seekTarget(p, 60), 1060)      // 60 s dentro de la ventana
  assert.equal(seekTarget(p, 0), 1000)       // el principio del DVR
  assert.equal(seekTarget(p, 99999), 1600)   // ni un segundo más allá del vivo
})

test('pickTrack: índice en el orden anunciado, o prefijo de idioma', () => {
  const list = [{ id: 3, language: 'es' }, { id: 7, language: 'es-419' },
                { id: 9, language: 'en' }]
  assert.equal(pickTrack(list, '0').id, 3)
  assert.equal(pickTrack(list, '2').id, 9)
  assert.equal(pickTrack(list, '5'), null)          // índice inexistente
  assert.equal(pickTrack(list, 'es').id, 3)         // el primero que encaja
  assert.equal(pickTrack(list, 'es-419').id, 7)     // etiqueta completa
  assert.equal(pickTrack(list, 'EN').id, 9)         // mayúsculas da igual
  assert.equal(pickTrack(list, 'fr'), null)         // lo que no hay no se inventa
  assert.equal(pickTrack(list, ''), null)
  assert.equal(pickTrack(undefined, 'es'), null)
})

test('applyCommand: la forma real del backend, aplicada con Shaka', () => {
  const p = ctlPlayer({ seekRange: { start: 0, end: 3600 },
    audio: [{ id: 1, language: 'es' }, { id: 2, language: 'en' }],
    text: [{ id: 5, language: 'es' }] })
  assert.equal(applyCommand(p, { id: 1, kind: 'seek', position: 120 }), 'seek')
  assert.deepEqual(p.seeks, [120])
  assert.equal(applyCommand(p, { id: 2, kind: 'audio', track: 'en' }), 'audio')
  assert.deepEqual(p.audioSel, [2])
  assert.equal(applyCommand(p, { id: 3, kind: 'subs', track: 'none' }), 'subs')
  assert.deepEqual(p.textSel, ['off'])             // «none» = subtítulos fuera
  assert.equal(applyCommand(p, { id: 4, kind: 'subs', track: 'es' }), 'subs')
  assert.deepEqual(p.textSel, ['off', 5])
})

test('applyCommand: lo que la instancia no puede hacer es un no-op honesto', () => {
  const p = ctlPlayer({ audio: [{ id: 1, language: 'es' }] })
  assert.equal(applyCommand(p, { id: 1, kind: 'audio', track: 'fr' }), '')
  assert.equal(applyCommand(p, { id: 2, kind: 'subs', track: 'es' }), '')
  assert.equal(applyCommand(p, { id: 3, kind: 'volumen', position: 5 }), '')
  assert.equal(applyCommand(p, null), '')
  assert.equal(applyCommand(null, { id: 1, kind: 'seek', position: 1 }), '')
  // un seek que Shaka rechaza (fuera de lo buscable) no rompe la página
  const angry = ctlPlayer()
  angry.seek = () => { throw new Error('outside seek range') }
  assert.equal(applyCommand(angry, { id: 1, kind: 'seek', position: 1 }), '')
})
