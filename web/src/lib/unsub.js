// «Dejar de seguir» a un canal: the endpoint is the declaration. A plugin
// that serves POST <router>/unsubscribe (body {channel, dry_run}) gets the
// UI — the core detects the route in its own table and says so in
// /api/plugins (`unsubscribe: true`); the SPA can't probe it itself because
// an unmatched GET falls into the SPA catch-all and answers HTML 200.
// The call MUTATES the owner's real account, so the views ask for an
// explicit confirmation first, and the section cache is only touched when
// the answer earned it: verified:true means the channel is gone from the
// list YouTube re-read; an error shows the plugin's reason and changes
// nothing.
import { api } from './api.js'
import { sectionCache } from './channelcache.js'

// pluginId → router prefix, from a /api/plugins answer (pure: the node
// tests pin it without a network)
export function unsubRouters(list) {
  return Object.fromEntries((list || [])
    .filter((p) => p?.unsubscribe && p?.router)
    .map((p) => [p.id, p.router]))
}

// the one answer feeds every card and grid, like the names beside it; an
// F5 re-reads it when a plugin update grows the route
let cache = null
export function resetUnsub() { cache = null }   // tests re-prime with their own answer

function routers() {
  if (!cache) {
    cache = api.get('/api/plugins')
      .then(unsubRouters)
      .catch(() => { cache = null; return {} })
  }
  return cache
}

export async function canUnsubscribe(pluginId) {
  if (!pluginId) return false
  return !!(await routers())[pluginId]
}

// One channel, the active account, the plugin's own endpoint. Throws with
// the plugin's reason (400 no session or bad ref, 404 not subscribed,
// 502 YouTube refused): the caller shows it and touches no cache.
export async function unsubscribeChannel(pluginId, ref, { dryRun = false } = {}) {
  const router = (await routers())[pluginId]
  if (!router) throw new Error('this plugin does not serve unsubscribe')
  return api.post(`${router}/unsubscribe`, { channel: ref, dry_run: !!dryRun })
}

// What a 200 says, in UI words: only verified:true is a confirmed goodbye
// (the row may disappear); false means YouTube still lists the channel,
// null that it wouldn't let us re-check — honest uncertainty, never a lie.
export function unsubMessage(res) {
  if (res?.verified === true) return { confirmed: true, key: 'unsub.done' }
  if (res?.verified === false) return { confirmed: false, key: 'unsub.stillListed' }
  return { confirmed: false, key: 'unsub.sentUnverified' }
}

// The account changed: every cached personal section of this provider may
// now be lying about this channel, so the whole family goes — the next
// visit re-reads the truth. The grid on screen drops the row it is showing
// in place, but the retired cache MANDATES over that optimistic goodbye:
// nothing re-banks a retired section, so a plugin that lied about the change
// gets painted back into reality on the next read (owner, 19-dic).
export function invalidateSections(pluginId, provider) {
  sectionCache.dropPrefix(`${pluginId}|${provider}|`)
}

// The card and the grid are separate views over one truth: the card acts,
// a mounted grid drops the row it is showing (the house event pattern,
// same as the toast).
export function announceUnsubscribed(detail) {
  window.dispatchEvent(new CustomEvent('vass:unsubscribed', { detail }))
}

export function onUnsubscribed(fn) {
  window.addEventListener('vass:unsubscribed', fn)
  return () => window.removeEventListener('vass:unsubscribed', fn)
}
