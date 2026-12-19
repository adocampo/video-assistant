// Row actions per section (quitar de Ver más tarde, unlike en Me gusta…):
// the endpoint is the declaration, same pattern as «Dejar de seguir». A
// plugin that serves POST <router>/section/mutate gets the flag in
// /api/plugins (`section_mutations: true`), and the sections themselves
// declare which actions they take (`mutations` in sections()) — the core
// already stripped the declaration if the route isn't there, so what the
// SPA is told is what the plugin can actually do.
// The call MUTATES the user's real account, so the views confirm first,
// and the section cache is only touched when the answer earned it:
// verified:true is the only flavor that takes the row out; an error shows
// the plugin's reason and changes nothing.
import { api } from './api.js'
import { cacheKey, sectionCache } from './channelcache.js'

// pluginId → router prefix, from a /api/plugins answer (pure: the node
// tests pin it without a network)
export function mutationRouters(list) {
  return Object.fromEntries((list || [])
    .filter((p) => p?.section_mutations && p?.router)
    .map((p) => [p.id, p.router]))
}

// the one answer feeds every grid, like the unsubscribe routers beside it;
// an F5 re-reads it when a plugin update grows the route
let cache = null
export function resetMutate() { cache = null }   // tests re-prime with their own answer

function routers() {
  if (!cache) {
    cache = api.get('/api/plugins')
      .then(mutationRouters)
      .catch(() => { cache = null; return {} })
  }
  return cache
}

export async function canMutate(pluginId) {
  if (!pluginId) return false
  return !!(await routers())[pluginId]
}

// One row, one action, the plugin's own endpoint. Throws with the plugin's
// reason (400 no session or bad ref, 404 not there, 502 refused): the caller
// shows it and touches no cache. dry_run is the test door — the UI never sets it.
export async function mutateSectionItem(pluginId, { section, ref, action, dryRun = false }) {
  const router = (await routers())[pluginId]
  if (!router) throw new Error('this plugin does not serve section mutations')
  return api.post(`${router}/section/mutate`,
                  { section, ref, action, dry_run: !!dryRun })
}

// What a 200 says, in UI words: only verified:true is a confirmed change
// (the row may disappear); false means the re-read still shows the item,
// null that the plugin wouldn't let us re-check — honest uncertainty, never
// a lie. Same three flavors as the unsubscribe answer.
export function mutateMessage(res) {
  if (res?.verified === true) return { confirmed: true, key: 'mutate.done' }
  if (res?.verified === false) return { confirmed: false, key: 'mutate.stillThere' }
  return { confirmed: false, key: 'mutate.sentUnverified' }
}

// --- the house semantics of a declared action (owner, 19-dic) --------------
// The action id is opaque to the core, but its WORDS are human, and the owner
// unified the UI around them: every removal wears the same minus — the row
// leaves the list, that's all the tile needs to say (the unlike's thumbs-down
// died: a minus is coherent with «quitar de Ver más tarde»). The additions
// wear the clear glyph the house dictates: like → thumb-up, watch later →
// clock-plus. A plugin may pin the semantics with `kind: "remove" | "add"`;
// its own `icon` only speaks for actions the house doesn't name.
const REMOVE_WORDS = /unlike|remove|delete|clear|hide|forget|quitar|borrar|ocultar|eliminar/
const LIKE_WORDS = /\blike\b|me gusta/
const LATER_WORDS = /watch[_ -]?later|watchlater|wlater|m[aá]s tarde/

// 'remove' | 'like' | 'watchlater' | 'add' | 'unknown' — one reading drives
// BOTH the icon and what a verified answer does to the grid: only removals
// take the row out (a like leaves the video where it is). The words name the
// fine semantics; `kind` pins the coarse one: a pinned remove is a removal
// whatever it says, and a pinned add can still be NAMED by its words — the
// va-yt lane declares like and watch-later with kind add, and the house
// still paints them thumb-up and clock-plus, not a generic plus.
export function mutationKind(m) {
  if (!m) return 'unknown'
  const text = `${m.action || ''} ${m.label || ''}`.toLowerCase()
  const words = REMOVE_WORDS.test(text) ? 'remove'
    : LIKE_WORDS.test(text) ? 'like'
    : LATER_WORDS.test(text) ? 'watchlater' : ''
  if (m.kind === 'remove') return 'remove'
  if (m.kind === 'add')
    return words === 'like' || words === 'watchlater' ? words : 'add'
  return words || 'unknown'
}

export function houseIcon(m) {
  const k = mutationKind(m)
  if (k === 'remove') return 'mdi-minus'
  if (k === 'like') return 'mdi-thumb-up-outline'
  if (k === 'watchlater') return 'mdi-clock-plus-outline'
  if (k === 'add') return m.icon || 'mdi-plus'
  return (m && m.icon) || 'mdi-dots-horizontal'
}

// verified:true is a confirmed change — but only a REMOVAL takes the row out
// of the grid. An addition (like, watch later) is confirmed by the toast and
// the row stands: the video doesn't leave Sugeridos because you liked it.
export function mutationTakesRowOut(m) {
  return mutationKind(m) === 'remove'
}

// The account changed for THIS apartado: its cached pages may now be lying
// about this row, so the section goes. The grid drops the row in place, but
// the retired cache mandates over that optimism: nothing re-banks a retired
// section, so a plugin that said verified:true yet still lists the row gets
// painted back on the next read (other apartados keep their memory: an
// unlike only changes Me gusta, it doesn't stale Suscripciones).
export function invalidateSection(pluginId, provider, sectionId) {
  sectionCache.drop(cacheKey(pluginId, provider, sectionId))
}

// The card and the grid are separate views over one truth: the card acts,
// a mounted grid drops the row it is showing (the house event pattern, same
// as the unsubscribe announce).
export function announceMutated(detail) {
  window.dispatchEvent(new CustomEvent('vass:mutated', { detail }))
}

export function onMutated(fn) {
  window.addEventListener('vass:mutated', fn)
  return () => window.removeEventListener('vass:mutated', fn)
}
