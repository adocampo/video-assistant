// Códecs que este navegador digiere de verdad (canPlayType). Se envía con
// cada play() para que el backend no nos mande vídeo mudo (p. ej. AC-3 en
// Firefox) ni transcode lo que ya reproduce bien.
let cached = null

export function browserCaps() {
  if (cached) return cached
  const v = document.createElement('video')
  const ok = (t) => { const r = v.canPlayType(t); return r !== '' && r !== 'no' }
  const audioMap = {
    aac: 'audio/mp4; codecs="mp4a.40.2"',
    mp3: 'audio/mpeg',
    ac3: 'audio/mp4; codecs="ac-3"',
    eac3: 'audio/mp4; codecs="ec-3"',
    opus: 'audio/webm; codecs="opus"',
    vorbis: 'audio/webm; codecs="vorbis"',
    flac: 'audio/flac',
    alac: 'audio/mp4; codecs="alac"',
  }
  const videoMap = {
    h264: 'video/mp4; codecs="avc1.640028"',
    vp8: 'video/webm; codecs="vp8"',
    vp9: 'video/webm; codecs="vp9"',
    av1: 'video/mp4; codecs="av01.0.05M.08"',
  }
  cached = {
    video: Object.entries(videoMap).filter(([, t]) => ok(t)).map(([c]) => c),
    audio: Object.entries(audioMap).filter(([, t]) => ok(t)).map(([c]) => c),
  }
  return cached
}
