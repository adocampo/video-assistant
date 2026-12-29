// DRM routing (phase 3): everything Shaka asks for rides through the VASS
// relay — the browser never talks to the DRM CDN cross-origin and never sees
// the license tokens (the relay injects the headers the resolve declared:
// x-tcdn-token on manifests/segments, nv-authorizations on licenses). The
// core's relay serves the MPD with the origin's <BaseURL> injected, so by
// the time Shaka expands its SegmentTemplates the URIs are origin-absolute
// and this filter can map them back to the seg relay — the same trick the
// portal plays with its multidrm.js request filter, pointed at us.
// Pure functions: testable without a browser, a CDM or a network.

// The relay token carried by a /play/plugin URL (the core's relay_token_of,
// same shape).
export function relayTokenOf(url) {
  const m = /\/play\/plugin\/([^/?#]+)/.exec(url || '')
  return m ? m[1] : ''
}

// base64url without padding: the seg relay reads its `u=` in this shape
// (mirrors the core's _plugin_b64u).
export function b64u(s) {
  const bytes = new TextEncoder().encode(s)
  let bin = ''
  for (const b of bytes) bin += String.fromCharCode(b)
  return btoa(bin).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '')
}

// An absolute http(s) url → its seg-relay url, extension kept (the route
// shape is the HLS relay's: /play/plugin/{token}/seg.{ext}?u=…).
export function segRelayUrl(token, absUrl) {
  let path = absUrl
  const hash = path.indexOf('#')
  if (hash >= 0) path = path.slice(0, hash)
  const q = path.indexOf('?')
  if (q >= 0) path = path.slice(0, q)
  const dot = path.lastIndexOf('.')
  const slash = path.lastIndexOf('/')
  let ext = dot > slash ? path.slice(dot + 1).toLowerCase() : ''
  if (!/^[a-z0-9]{1,5}$/.test(ext)) ext = 'bin'
  return `/play/plugin/${token}/seg.${ext}?u=${b64u(absUrl)}`
}

// Shaka's request-filter hook for manifests and segments: our own urls (the
// relayed manifest) pass untouched; anything else — the origin-absolute URLs
// born from the injected BaseURL — routes through the seg relay. The relay's
// guard is the bouncer: it only serves hosts the manifest itself named.
export function routeToRelay(uri, token) {
  if (!token || !/^https?:\/\//i.test(uri)) return uri
  if (typeof location !== 'undefined' && uri.startsWith(location.origin)) return uri
  return segRelayUrl(token, uri)
}

// Registers the request filter on a Shaka player's networking engine. The
// embedded launch page had no filter at all — live bug caught by the V4
// test: the relayed manifest carries the origin's BaseURL, so expanded
// segments are origin-absolute URIs and, unrouted, the browser hits the DRM
// CDN cross-origin with no token headers → silent stall (manifest 200,
// license 200, zero segments). Licenses pass untouched (their URL already
// points at our license relay); everything else routes through the seg
// relay. Same hook the SPA registers in webplayer.js's createShaka.
export function attachSegFilter(player, shaka, token) {
  player.getNetworkingEngine().registerRequestFilter((type, request) => {
    if (type === shaka.net.NetworkingEngine.RequestType.LICENSE) return
    request.uris = request.uris.map((u) => routeToRelay(u, token))
  })
}

// The play response's DRM announcement → what Shaka needs (null when the
// item isn't DRM: every Shaka branch sits behind this check, so plugins
// without DRM never touch it). `cert` is a licensor's Widevine service
// certificate (base64): public, installed in the CDM before the first
// license — Prime Video refuses honest challenges without it. `tolerate`
// means the licensor hands back output-restricted keys that the CDM
// decrypts anyway (Prime): the Shaka build lets them through.
export function drmFromPlay(r) {
  const d = r?.drm
  if (!d || !d.keySystem || !d.license) return null
  return { keySystem: String(d.keySystem), license: String(d.license),
           cert: d.cert ? String(d.cert) : '',
           tolerate: !!d.tolerate_restricted }
}

// base64 → the bytes Shaka wants for drm.advanced.serverCertificate
export function b64Bytes(b64) {
  const raw = atob(b64)
  const out = new Uint8Array(raw.length)
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i)
  return out
}
