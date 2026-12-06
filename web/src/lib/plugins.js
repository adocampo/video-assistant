// Fuentes aportadas por plugins, compartidas por Browse/Búsqueda/Movies/
// Series/TV. Un proveedor navegable aparece en /api/browse con kind='plugin';
// `media` ('movie' | 'show' | 'tv') dice lo suyo — si el plugin no lo declara,
// tiramos de heurística sobre id/título hasta que lo declaren.
import { api } from './api'

export function guessMedia(r) {
  if (r.media) return r.media
  const s = `${r.id} ${r.title || ''}`.toLowerCase()
  if (/(live|direct|canal|\btv\b|tele)/.test(s)) return 'tv'
  if (/(movie|pel[ií]|film|cine)/.test(s)) return 'movie'
  if (/(serie|\bshow\b|ficción|ficcion)/.test(s)) return 'show'
  return ''
}

// En qué filtros de la rejilla (Movies / TV Shows) ofrece el core a un
// proveedor: lo declarado (`media`) manda; si no declara, se adivina — y un
// proveedor puede tener sentido en varios (Documentales se busca tanto con
// las pelis como con las series). Clave: kinds; `media` se mantiene para lo
// que solo entiende de uno (la guía de TV).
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

// fuentes de plugin navegables: [{id, title, plugin, pluginId, media, detail}]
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

// estado de los plugins instalados, por si hace falta el interruptor:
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

// fecha RTVE («06-12-2026 02:20:00») → epoch ms; NaN si no se reconoce
export function parseRtveDate(s) {
  const m = /^(\d{2})-(\d{2})-(\d{4}) (\d{2}):(\d{2}):(\d{2})$/.exec(s || '')
  if (!m) return NaN
  return new Date(+m[3], +m[2] - 1, +m[1], +m[4], +m[5], +m[6]).getTime()
}
