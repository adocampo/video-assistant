// The recent-playbacks table (Ajustes → Reproductores). The server already
// asks HA for the real state of every row that claims to be playing (a
// stored «playing» is a snapshot from launch time and the device may have
// stopped on its own); the one truth only this tab knows is its own <video>:
// a row for this tab's browser player wears what the web player is really
// doing, and a row whose player doesn't answer stays «desconocido» — the
// list vouches only for what it can see.

// Effective state of a history row: the server's honest answer, corrected
// for this tab's own playback (the browser player has no HA sensor). Only
// rows the core still holds as «playing» are candidates for the lie.
export function histState(h, ctx = {}) {
  if (h.stored_state !== undefined ? h.stored_state !== 'playing'
      : h.state !== 'playing')
    return h.state
  if (ctx.browserPlayerId != null && h.player_id === ctx.browserPlayerId
      && ctx.webActive)
    return ctx.webPlaying ? 'playing' : 'paused'
  return h.state
}

// A row you can press stop on: one that is really active — or one the server
// couldn't verify («desconocido») but that was launched and never stopped:
// for a row that may be lying, stop is the honest way to settle it. Stopping
// a row that already ended would be theatre.
export function canStop(h, state) {
  if (state === 'playing' || state === 'paused') return true
  const stored = h.stored_state ?? h.state
  return state === 'desconocido' && (stored === 'playing' || stored === 'paused')
}

// The «Vía» label: the source recorded at launch (plex, dispatcharr, local,
// the plugin's name). Rows older than the column get it derived server-side;
// nothing left to say, the chip stays home instead of lying «directo».
export function viaLabel(h) {
  return h.source || ''
}
