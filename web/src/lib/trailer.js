// The trailer helpers. The `yt:` declarer rule (a provider had to DECLARE it
// resolved yt: refs for the TMDB card to offer its Trailer to a device)
// died 20-dic: every ficha now plays the trailer in its own hero through the
// embed below, no plugin in the middle.

// The hero player's embed (owner, 20-dic: the trailer plays INSIDE the ficha,
// as the hero, not on another screen): the YouTube key TMDB publishes, served
// nocookie, autoplaying from the click that asked for it, fullscreen-capable.
// `muted` is the autoplay policy of the browsers (owner, 20-dic): a ficha that
// opens by itself can only start the video EN MUDO; the overlay unmutes it.
// enablejsapi is what lets the overlay mute/unmute through ytCommand below,
// no API script loaded. controls=0 (owner, 20-dic: «el pause no queda
// profesional»): YouTube's native chrome — the giant center pause included —
// is gone; the house's own overlay (mute/fullscreen/close) is the only UI.
// Pure so the tests can pin the shape.
export function ytEmbed(key, muted = false) {
  if (!key) return ''
  return 'https://www.youtube-nocookie.com/embed/'
    + encodeURIComponent(key)
    + '?autoplay=1&controls=0&rel=0&modestbranding=1&playsinline=1&enablejsapi=1'
    + (muted ? '&mute=1' : '')
}

// The iframe API speaks postMessage of JSON commands (the enablejsapi=1 above
// is what opens the door). One-liners for mute/unMute, no script tag.
export function ytCommand(func, ...args) {
  return JSON.stringify({ event: 'command', func, args })
}

// ── the hero's autoplay: independent switches (Settings → Interface, owner, 21-dic)
// The four-mode choice died into switches riding /api/settings:
//   heroAuto: 'off' | 'trailer' | 'theme' — what starts by itself when a
//     card opens ('off' = fanart only, and the universal answer when the
//     preferred thing is missing and there's no fallback);
//   heroTrailerSound / heroThemeSound: the trailer / the tune start WITH
//     sound whenever they intervene on their own (autoplay included,
//     fallback included);
//   heroFallback: when the preferred is missing, try THE OTHER one with its
//     own settings.
// The server migrates the old `trailerAutoplay` (boolean or four modes),
// so the SPA only ever sees the new shape.

export const HERO_AUTOS = ['off', 'trailer', 'theme']

export function heroAuto(raw) {
  const s = String(raw ?? 'off').trim()
  return HERO_AUTOS.includes(s) ? s : 'off'
}

// Has the page had a user gesture? The browsers only let audio out after one
// (sticky activation): a card opened by a click on its tile may start with
// sound; a direct load/F5 may not — Chrome wouldn't even roll an unmuted
// embed, so the honest start there is muted with an unmute invite. Browsers
// without the API are treated as activated (they're old enough that the
// policy itself is laxer; the worst case is the embed staying paused).
export function userActivated() {
  return !!navigator.userActivation?.hasBeenActive
}

// What the hero does when a card opens, decided from the switches and what
// the card has (pure: the two hero wearers — DetailShell and the TMDB card —
// share one brain, and the tests nail it). The preferred thing missing:
// with the fallback on, THE OTHER one steps in with its own settings (tune
// asked for, no tune → the trailer with the trailer's switches; trailer
// asked for, no trailer → the tune if there is one); with it off, fanart.
// Sound follows each source's own switch, but the browsers only let audio
// out after a gesture: without one the honest start is muted WITH an unmute
// invite (after a click it speaks, after F5 it whispers). The manual play
// button is none of this business: it always starts with sound.
export function heroPlan(cfg, { hasTrailer, hasTheme, activated }) {
  const auto = heroAuto(cfg?.heroAuto)
  let pick = null
  if (auto === 'trailer' && hasTrailer) pick = 'trailer'
  else if (auto === 'theme' && hasTheme) pick = 'theme'
  else if (auto !== 'off' && cfg?.heroFallback)
    pick = auto === 'theme' && hasTrailer ? 'trailer'
         : auto === 'trailer' && hasTheme ? 'theme' : null
  if (!pick) return { play: 'none' }
  const sound = pick === 'theme' ? !!cfg.heroThemeSound : !!cfg.heroTrailerSound
  return { play: pick,
           muted: !sound || !activated,
           unmuteInvite: sound && !activated }
}
