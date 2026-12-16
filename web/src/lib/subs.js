// The track popup's one pure decision: can this subtitle swap ride the live
// player? A sidecar VTT mounts as a <track> over the stream that's already
// playing — no relaunch, position and sound untouched. Subtitles that live
// INSIDE the stream (the master's own renditions) can only change by going
// through the relay, so those still relaunch (at the position we were).
// Pure so the node tests can pin it; players.js applies the answer.

const findSub = (tracks, v) =>
  (tracks?.subs || []).find((t) => String(t.index) === String(v))

// returns the VTT url to mount ('' = take the sidecar off) or null when a
// relaunch is needed. Only this tab's player with a sidecar on one side of
// the swap qualifies; an audio change always needs the relay.
export function sidecarSwap(tracks, curSubs, nextSubs, audioChanged, webActive) {
  if (!webActive || audioChanged) return null
  const next = findSub(tracks, nextSubs)
  if (next?.vtt) return next.vtt
  // taking a sidecar off («no subtitles» or back to default): same trick,
  // just mount nothing — but only if what's on NOW is a sidecar, or the
  // relaunch is the honest answer (master renditions ride the stream)
  const cur = findSub(tracks, curSubs)
  if (cur?.vtt && (!next || !next.vtt)
      && (nextSubs === '' || nextSubs === 'none' || nextSubs == null))
    return ''
  return null
}
