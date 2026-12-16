// The resolution ladder a plugin's resolve announces (contract,
// docs/plugins.md: `qualities: [{q, label?}]` — only the heights the plugin
// really offers). The ficha hangs its resolution selector on this and the
// play rides the choice back as ?q= on the master URL; the saved pick
// (lib/watch's playPrefs, per user) only sticks when this video offers it.

// the announce list → v-select items ({title, value}), sanitized ascending:
// junk entries ride off, duplicates collapse, a missing label becomes «240p»
export function qualityChoices(announce) {
  const seen = new Set()
  const out = []
  for (const x of Array.isArray(announce) ? announce : []) {
    const h = Math.round(Number(x?.q))
    if (!Number.isFinite(h) || h <= 0 || seen.has(h)) continue
    seen.add(h)
    out.push({ title: String(x.label || `${h}p`), value: String(h) })
  }
  return out.sort((a, b) => Number(a.value) - Number(b.value))
}

// the height saved for the item, kept only if this ladder carries it:
// a 720 saved on one video must not ride a video that stops at 360
export function savedQuality(saved, choices) {
  const q = String(saved?.q || '')
  return choices.some((c) => c.value === q) ? q : ''
}
