// Pure logic of the embedded player page: what to play, how to configure
// Shaka, and what the user should read when it fails. No DOM and no Shaka
// import here on purpose: node can test it (web/tests/embedded.test.mjs).

// The public Widevine sample and the authorized configuration, identical
// to techo5-webplayer's renderer demo (cmd/renderer/demo.html): Sintel
// over Google's demo licensor, H.264 + AAC, a height cap by viewport and
// small buffers for weak devices. Development only — never a commercial
// provider's content.
export const DEMO = {
  title: 'Widevine demo',
  mpd: 'https://storage.googleapis.com/shaka-demo-assets/angel-one-widevine/dash.mpd',
  license: 'https://proxy.uat.widevine.com/proxy',
  keySystem: 'com.widevine.alpha',
}

// The Show 5 screen is 960x480: at that width (or less) the demo caps to
// 360p, elsewhere 480p. Same rule the renderer demo applies.
export function demoConfig(width) {
  const height = width <= 960 ? 360 : 480
  return {
    drm: { servers: { [DEMO.keySystem]: DEMO.license } },
    preferredVideoCodecs: ['avc1'],
    preferredAudioCodecs: ['mp4a'],
    restrictions: { minHeight: height, maxHeight: height },
    streaming: { bufferingGoal: 8, rebufferingGoal: 2, bufferBehind: 6 },
  }
}

// Map a failure to what the page shows. `kind` drives the behavior
// (gesture asks for a tap, the rest are honest dead ends); the text is
// for the user, in the page's language (development page: English).
export function describeError(err) {
  const name = (err && err.name) || ''
  if (name === 'NotAllowedError' || name === 'NotSupportedError')
    return { kind: 'gesture', text: 'Autoplay blocked — tap to play' }
  const code = err && err.code
  if (code === 6001 || code === 6002)
    return { kind: 'cdm', text: 'No Widevine CDM in this browser' }
  if (code === 6003 || code === 6007)
    return { kind: 'license', text: `The license was refused (code ${code})` }
  if (code === 4008 || code === 4009)
    return { kind: 'license', text: `The license request failed (code ${code})` }
  if (code === 1000 || code === 1001 || code === 1002)
    return { kind: 'network', text: 'Cannot reach the manifest or the license' }
  if (code === 3001 || code === 3002)
    return { kind: 'network', text: 'The manifest could not be fetched' }
  return { kind: 'fatal',
           text: `Playback failed${code ? ` (code ${code})` : ''}` }
}

// The demo asset carries WebVTT subtitles (en, el, fr, pt-BR): pick the
// English ones right after load, exactly like the renderer demo does (W
// commit c5962ef). Shaka 5 has no text-visibility API: a selected text
// track is the rendered one, and selectTextTrack is a no-op when the
// content has no such track — pages without subtitles are unaffected.
export function selectDemoSubtitles(player) {
  const tracks = player.getTextTracks() || []
  const en = tracks.find((t) => (t.language || '').startsWith('en'))
  if (en) player.selectTextTrack(en)
}

// Where the page plays: /player/demo is the only page V1 ships.
// /player/r/{id} arrives with V2; anything else is not ours to play.
export function pageMode(pathname) {
  if (pathname === '/player/demo') return 'demo'
  if (/^\/player\/r\/[^/]+$/.test(pathname)) return 'launch'
  return 'unknown'
}
