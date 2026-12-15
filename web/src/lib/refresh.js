// Background refresh for views that must not go stale while they're on
// screen. The home's «Continue watching» only moves when the server is
// asked again, and nobody presses the browser's reload out of habit: the
// owner watched progress in Plex that never reached the row until a hard
// refresh. So: reload when the tab comes back to the user (visibilitychange
// and focus — tabs, and windows that lost focus to another app) and gently
// on a timer while the tab is visible. A burst of events (alt-tab fires
// both) collapses into one reload, and a hidden tab never asks.
//
// The globals are injectable so the node tests can fake the document and
// count the reloads without a DOM runner.

export function attachAutoRefresh(load, {
  doc = globalThis.document,
  win = globalThis.window,
  everyMs = 60_000,
  coalesceMs = 250,
} = {}) {
  let due = null
  const soon = () => {
    if (due) return
    due = setTimeout(() => {
      due = null
      if (!doc.hidden) load()
    }, coalesceMs)
  }
  const onVisible = () => { if (!doc.hidden) soon() }
  doc.addEventListener('visibilitychange', onVisible)
  win.addEventListener('focus', onVisible)
  const timer = setInterval(onVisible, everyMs)
  return () => {
    clearTimeout(due)
    due = null
    doc.removeEventListener('visibilitychange', onVisible)
    win.removeEventListener('focus', onVisible)
    clearInterval(timer)
  }
}
