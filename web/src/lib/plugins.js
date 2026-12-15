// Sources contributed by plugins, shared by Browse/Search/Movies/Series/TV.
// A browsable provider shows up in /api/browse with kind='plugin'; `media`
// ('movie' | 'show' | 'tv') says what it is — if the plugin doesn't declare
// it, we fall back to heuristics on id/title until it does.
import { ref } from 'vue'
import { api } from './api'
import { indexPluginIcons, lookupIcon } from './pluginIcons'

// Plugin icons: the brand lives in the plugin package (the core ships none),
// so one lazy fetch of /api/plugins feeds every badge, list and card in the
// app. The answer is cached for the page's lifetime — a plugin updated from
// the marketplace wears its icon on the next reload. pluginIcon() answers by
// plugin id, provider id or display name ('' = the source rides the glyph).
const iconIndex = ref(indexPluginIcons([]))
let iconsPromise = null

export function ensurePluginIcons() {
  if (!iconsPromise) {
    iconsPromise = api.get('/api/plugins')
      .then((list) => { iconIndex.value = indexPluginIcons(list) })
      .catch(() => { iconsPromise = null })   // a dead api retries next time
  }
  return iconsPromise
}

export function pluginIcon(id = '', name = '') {
  ensurePluginIcons()
  return lookupIcon(iconIndex.value, id, name)
}

export function guessMedia(r) {
  if (r.media) return r.media
  const s = `${r.id} ${r.title || ''}`.toLowerCase()
  if (/(live|direct|canal|\btv\b|tele)/.test(s)) return 'tv'
  if (/(movie|pel[ií]|film|cine)/.test(s)) return 'movie'
  if (/(serie|\bshow\b|ficción|ficcion)/.test(s)) return 'show'
  return ''
}

// Which grid filters (Movies / TV Shows) the core offers a provider in: the
// declared one (`media`) wins; if it doesn't declare, it is guessed — and a
// provider can make sense in several (Documentaries is searched both with
// movies and with series). Key: kinds; `media` is kept for what only
// understands one (the TV guide).
export function guessKinds(r) {
  if (r.media) return [r.media]
  const s = `${r.id} ${r.title || ''}`.toLowerCase()
  if (/(live|direct|canal|\btv\b|tele)/.test(s)) return ['tv']
  if (/(movie|pel[ií]|film|cine)/.test(s)) return ['movie']
  if (/(documental|docs?\b|arte)/.test(s)) return ['movie', 'show']
  if (/(serie|\bshow\b|ficción|ficcion|infantil|kids|clan|informativo|news|deporte|sports)/.test(s))
    return ['show']
  return []
}

// browsable plugin sources: [{id, title, plugin, pluginId, media, detail}]
export async function loadPluginSources() {
  try {
    const browsable = await api.get('/api/browse')
    return browsable.filter((r) => r.kind === 'plugin').map((r) => ({
      id: r.id, title: r.title, plugin: r.sub, pluginId: r.plugin_id,
      media: guessMedia(r), kinds: guessKinds(r), detail: !!r.detail,
    }))
  } catch {
    return []
  }
}

// State of installed plugins, in case the toggle is needed:
// {id: {name, enabled, providers}}
export async function loadPluginStatus() {
  try {
    const list = await api.get('/api/plugins')
    return Object.fromEntries((list || []).map((p) => [p.id, {
      name: p.name || p.id,
      enabled: p.state !== 'disabled',
      failed: p.state === 'failed',
      providers: p.providers || [],
    }]))
  } catch {
    return {}
  }
}

// RTVE date ("06-12-2026 02:20:00") → epoch ms; NaN if not recognized
export function parseRtveDate(s) {
  const m = /^(\d{2})-(\d{2})-(\d{4}) (\d{2}):(\d{2}):(\d{2})$/.exec(s || '')
  if (!m) return NaN
  return new Date(+m[3], +m[2] - 1, +m[1], +m[4], +m[5], +m[6]).getTime()
}
