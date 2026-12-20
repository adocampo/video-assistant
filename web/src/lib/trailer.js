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

// ── the hero's four modes (Settings → Interface, owner, 20-dic) ──────────────
// The old boolean toggle died into a choice: nothing / trailer muted (the old
// ON) / trailer WITH sound / the show's theme song. The value rides the same
// `trailerAutoplay` key of /api/settings; the server already migrates the
// old boolean, but heroMode stays backward-compatible all the same.

export const HERO_MODES = ['off', 'trailer_muted', 'trailer_sound', 'theme']

export function heroMode(raw) {
  if (raw === true) return 'trailer_muted'   // the old ON was the muted trailer
  if (raw === false || raw == null) return 'off'
  return HERO_MODES.includes(raw) ? raw : 'off'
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

// What the hero does when a card opens, decided from the mode and what the
// card has (pure: the two hero wearers — DetailShell and the TMDB card —
// share one brain, and the tests nail it). 'theme' without a song falls
// back to the MUTED trailer (the base the house chose: whoever asked for a
// tune shouldn't be surprised by a trailer blasting at full volume); no
// trailer either, nothing starts. The manual play button is none of this
// business: it always starts with sound.
export function heroPlan(mode, { hasTrailer, hasTheme, activated }) {
  const m = heroMode(mode)
  if (m === 'theme' && hasTheme) return { play: 'theme' }
  if (m === 'off' || !hasTrailer) return { play: 'none' }
  if (m === 'trailer_sound')
    return { play: 'trailer', muted: !activated, unmuteInvite: !activated }
  return { play: 'trailer', muted: true, unmuteInvite: false }
}
