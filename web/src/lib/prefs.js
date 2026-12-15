import { ref } from 'vue'
import { api } from './api'

// Per-user preferences, stored server-side (KV prefs:{user.id}) so they
// follow the user to any browser. Today: the subtitle style of the
// integrated web player. (The names carry "user" on purpose: lib/watch's
// loadPrefs/savePrefs are the per-ITEM audio/subs choices, a different thing.)
export const prefs = ref({ subStyle: 'default', subColor: 'white',
                           searchHistory: [], personView: 'list' })

export async function loadUserPrefs() {
  try { prefs.value = { ...prefs.value, ...(await api.get('/api/prefs')) } }
  catch { /* defaults stand */ }
  applySubStyle()
  return prefs.value
}

export async function saveUserPrefs(patch) {
  prefs.value = { ...prefs.value, ...patch }   // optimistic: the style is live
  applySubStyle()
  try { prefs.value = { ...PREF_DEFAULTS, ...(await api.put('/api/prefs', patch)) } }
  catch { /* the optimistic value stays until the next load */ }
  return prefs.value
}

const PREF_DEFAULTS = { subStyle: 'default', subColor: 'white',
                        searchHistory: [], personView: 'list' }
const COLORS = { white: '#ffffff', yellow: '#ffe100' }

// The browser paints WebVTT cues itself — RTVE's VTT carries no STYLE block,
// so the opaque box the owner saw is the UA default, and ::cue is our lever.
// The box is ALWAYS translucent: an opaque band over the picture is exactly
// what the complaint was. The outline style drops the box and reads on a
// four-way shadow instead.
export function applySubStyle() {
  const { subStyle, subColor } = prefs.value
  let el = document.getElementById('vass-substyle')
  if (subStyle === 'default') { if (el) el.remove(); return }
  const color = COLORS[subColor] || COLORS.white
  const css = subStyle === 'outline'
    ? `video.wp-video::cue { color:${color}; background:transparent;`
      + ` text-shadow:-2px -2px 0 #000,2px -2px 0 #000,-2px 2px 0 #000,`
      + `2px 2px 0 #000,0 2px 4px rgba(0,0,0,.9); }`
    : `video.wp-video::cue { color:${color}; background:rgba(0,0,0,.55); }`
  if (!el) {
    el = document.createElement('style')
    el.id = 'vass-substyle'
    document.head.appendChild(el)
  }
  el.textContent = css
}
