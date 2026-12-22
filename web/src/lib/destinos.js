// Central destination filter (§V4.2): ONE function, reused by every selector
// that lists screens (PlayButton, ChannelPlayButton, TVGuideView,
// GuideProgramDetail, SeriesDetailView, FileDetailDialog, …). The backend
// stays the authority — it decides the road at play time and rejects what it
// must, even for a stale client — so this filter only withholds a
// destination when it KNOWS the content is protected and the destination
// cannot take it. No fabricated knowledge, no lying selector.
//
// The honest rule: DRM is filtered only when it is KNOWN — the plugin card's
// `drm` field (a keySystem string, announced side-effect-free by the
// provider). A techo5 Show whose webplayer is not ready cannot take
// known-DRM content (its resolve would answer an honest 400), so it is
// marked unavailable WITH the reason the availability summary already
// carries. DRM unknown → the destination stays selectable and the backend
// decides. Everything else (browser, groups, generic players) stays.

// The DRM the item's card announces: a keySystem string (`item.drm`) or a
// {keySystem} object. '' when the item says nothing — DRM unknown.
export function itemDrm(item) {
  const d = item && item.drm
  if (typeof d === 'string') return d
  if (d && typeof d === 'object' && d.keySystem) return String(d.keySystem)
  return ''
}

// Can this destination take this item? {ok, code}: `code` is a stable
// reason code (the webplayer availability summary's `reason_code`) for the
// UI to translate — never embedded prose. ok:true means «selectable»; it is
// NOT a promise the backend will accept (it stays the authority).
export function destinoOcupado(p, item = null) {
  if (!p) return { ok: false, code: '' }
  // this tab's own web player: it plays everything VA can resolve, DRM
  // included (Shaka + Widevine when the resolve declares a licensor)
  if (p.kind === 'browser') return { ok: true, code: '' }
  // native devices (the Show's own player, panels, generic): the legacy
  // road. Only a KNOWN-DRM item on a Show without a ready webplayer is
  // refused here; groups and members stay for the backend to judge.
  if (p.kind !== 'techo5') return { ok: true, code: '' }
  const wp = p.webplayer
  if (!wp || wp.ready) return { ok: true, code: '' }   // ready, or nothing known
  if (!itemDrm(item)) return { ok: true, code: '' }    // DRM unknown → backend
  return { ok: false, code: wp.reason_code || 'unavailable' }
}

// The selector's view of the player list: every destination annotated with
// whether it can take the item and why not. Selectors render this; the
// backend still has the last word at play time.
export function destinosDisponibles(lista, item = null) {
  return (lista || []).map((p) => ({ p, ...destinoOcupado(p, item) }))
}