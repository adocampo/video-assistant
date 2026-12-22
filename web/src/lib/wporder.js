// The webplayer order as the bar sees it (V4 integration). Two producers
// speak: the server's now_playing merge sends the order in snake_case
// (launch_id, state) and this tab's own record (set at launch) in camelCase
// (launchId, state). Normalize at the entry point so every consumer — the
// approval URL, the state chip, the scoped close — sees one shape. A live
// test caught the gap when the merge reached the bar with launch_id and the
// approval posted to /api/webplayer/undefined/approve (404).
export function wpOrderWebplayer(w) {
  if (!w) return null
  return { launchId: w.launchId ?? w.launch_id, state: w.state }
}
