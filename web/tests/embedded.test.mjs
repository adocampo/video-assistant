// La lógica pura del reproductor embebido (página /player/demo): la misma
// muestra y configuración que el demo del renderer de techo5-webplayer, y
// los mensajes honestos para cada fallo. Sin DOM ni Shaka: node la prueba tal.
import test from 'node:test'
import assert from 'node:assert/strict'
import { DEMO, demoConfig, describeError, pageMode, selectDemoSubtitles }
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
