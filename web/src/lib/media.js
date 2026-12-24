// Let go of a media element for good. pause() alone (or removing the element
// from the page) leaves a paused media session behind: Android keeps its
// «now playing» notification (and the watch mirrors it). Dropping the source
// is what ends the session.
export function releaseMedia(el) {
  if (!el) return
  el.pause()
  el.removeAttribute('src')
  el.load()
}
