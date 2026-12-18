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

// The account changed for THIS apartado: its cached pages may now be lying
// about this row, so the section goes — the grid on screen re-saves its own
// corrected rows right after (other apartados keep their memory: an unlike
// only changes Me gusta, it doesn't stale Suscripciones).
export function invalidateSection(pluginId, provider, sectionId) {
  sectionCache.drop(cacheKey(pluginId, provider, sectionId))
}
