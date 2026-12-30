// El enrutado DRM (fase 3): la forma de las urls del relay de segmentos y la
// declaración del play. Las mismas constantes que el core (_plugin_b64u): si
// aquí cambia algo, el relay deja de reconocer el `u=`.
import test from 'node:test'
import assert from 'node:assert/strict'
import { b64u, segRelayUrl, routeToRelay, relayTokenOf, drmFromPlay,
         attachSegFilter }
  from '../src/lib/drm.js'

test('relayTokenOf: el token dentro de nuestras urls de relay', () => {
  assert.equal(relayTokenOf('/play/plugin/AbC?fmt=mpd'), 'AbC')
  assert.equal(relayTokenOf('http://h:8099/play/plugin/XyZ/license'), 'XyZ')
  assert.equal(relayTokenOf('http://h/files/1/v.mkv'), '')
  assert.equal(relayTokenOf(''), '')
})

test('b64u: base64url sin relleno, byte a byte como el core', () => {
  // vector calcuado con vass.playback._plugin_b64u
  assert.equal(b64u('https://vod.example.com/v/v1-180648-i-1.m4s'),
               'aHR0cHM6Ly92b2QuZXhhbXBsZS5jb20vdi92MS0xODA2NDgtaS0xLm00cw')
  assert.equal(b64u('https://o/a/b'), 'aHR0cHM6Ly9vL2EvYg')
  assert.ok(!b64u('x').includes('='))
})

test('segRelayUrl: la ruta del relay con la extensión del recurso', () => {
  const u = 'https://vod.example.com/v/v1-180648-i-1.m4s'
  assert.equal(segRelayUrl('tok', u), `/play/plugin/tok/seg.m4s?u=${b64u(u)}`)
  // query y fragment no cuentan para la extensión; sin extensión o rara → bin
  assert.ok(segRelayUrl('t', 'https://o/a.m4s?tok=1').startsWith('/play/plugin/t/seg.m4s'))
  assert.ok(segRelayUrl('t', 'https://o/a.m4s#f').startsWith('/play/plugin/t/seg.m4s'))
  assert.ok(segRelayUrl('t', 'https://o/init').startsWith('/play/plugin/t/seg.bin'))
  assert.ok(segRelayUrl('t', 'https://o/a.verylongext').startsWith('/play/plugin/t/seg.bin'))
})

test('routeToRelay: lo nuestro intacto, lo del origen pasa por el relay', () => {
  const origin = 'https://vod.example.com/v/v1-1.m4s'
  assert.equal(routeToRelay(origin, 'tok'), segRelayUrl('tok', origin))
  // la url del manifest ya es nuestra (relativa o misma origem): intacta
  assert.equal(routeToRelay('/play/plugin/tok?fmt=mpd', 'tok'), '/play/plugin/tok?fmt=mpd')
  assert.equal(routeToRelay('blob:https://x/y', 'tok'), 'blob:https://x/y')
  // sin token no hay relay que valga
  assert.equal(routeToRelay(origin, ''), origin)
})

test('drmFromPlay: la declaración del play → lo que Shaka necesita', () => {
  const r = { drm: { keySystem: 'com.widevine.alpha', license: 'http://v/play/plugin/t/license' } }
  assert.deepEqual(drmFromPlay(r), { keySystem: 'com.widevine.alpha',
                                     license: 'http://v/play/plugin/t/license',
                                     cert: '', tolerate: false })
  // el certificado y la tolerancia a claves output-restricted viajan si el
  // play los declara (Prime las declara; el reproductor las pinta igual)
  const r2 = { drm: { keySystem: 'com.widevine.alpha', license: 'http://l',
                     cert: 'Zm9v', tolerate_restricted: true } }
  assert.deepEqual(drmFromPlay(r2), { keySystem: 'com.widevine.alpha',
                                      license: 'http://l', cert: 'Zm9v',
                                      tolerate: true })
  assert.equal(drmFromPlay({}), null)
  assert.equal(drmFromPlay({ drm: { keySystem: 'com.widevine.alpha' } }), null)
  assert.equal(drmFromPlay({ drm: { license: 'http://l' } }), null)
  assert.equal(drmFromPlay(null), null)
})

// Shaka's networking engine, stubbed: the fake player records the hook. The
// real constants don't matter — the hook only compares against LICENSE.
const FAKE_SHAKA = {
  net: { NetworkingEngine: { RequestType: { STREAM: 1, SEGMENT: 3, LICENSE: 4 } } },
}

function fakePlayer() {
  let hook = null
  return {
    hook: () => hook,
    getNetworkingEngine: () => ({
      registerRequestFilter: (f) => { hook = f },
    }),
  }
}

// El bug en vivo de la página embebida: sin filtro, el navegador iba directo
// al CDN DRM (cross-origin, sin cabeceras) y los segmentos nunca llegaban —
// «Loading» eterno con manifest y license en 200.
test('attachSegFilter: segmentos y manifiestos al relay, licencias intactas', () => {
  const p = fakePlayer()
  attachSegFilter(p, FAKE_SHAKA, 'tok')
  assert.ok(p.hook(), 'the hook must be registered')
  const origin = 'https://vod.example.com/v/v1-180648-i-1.m4s'
  const seg = { uris: [origin] }
  p.hook()(FAKE_SHAKA.net.NetworkingEngine.RequestType.SEGMENT, seg)
  assert.deepEqual(seg.uris, [segRelayUrl('tok', origin)])
  const lic = { uris: ['https://v/play/plugin/tok/license'] }
  p.hook()(FAKE_SHAKA.net.NetworkingEngine.RequestType.LICENSE, lic)
  assert.deepEqual(lic.uris, ['https://v/play/plugin/tok/license'])
})

test('attachSegFilter: sin token del relay no se reescribe nada', () => {
  const p = fakePlayer()
  attachSegFilter(p, FAKE_SHAKA, '')
  const req = { uris: ['https://vod.example.com/v/v1.m4s'] }
  p.hook()(FAKE_SHAKA.net.NetworkingEngine.RequestType.SEGMENT, req)
  assert.deepEqual(req.uris, ['https://vod.example.com/v/v1.m4s'])
})
