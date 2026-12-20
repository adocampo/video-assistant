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
