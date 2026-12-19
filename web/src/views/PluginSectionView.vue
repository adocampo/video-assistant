<script setup>
// The view the sidebar entry opens — and the ROOT of the plugin: the sidebar
// entry is the parent (owner, 19-dic), so there is no back arrow anywhere:
// the header crumb «Plugins · YouTube · apartado» is a crumb, not a door.
// A TAB per apartado the provider declares
// (sections()), in the declared order, landing on the one it marks `main`
// (contract: docs/plugins.md — the core and the SPA never reorder). Each tab
// wears the items on the ONE grid every plugin list rides — the channel grid
// (owner, lot 4: 16:9 thumbs with title, date and views, never a narrow
// list) — and a click opens the usual full-screen ficha (or the popup when
// movieDetail says so); the hub never plays blind. A playlist is just another
// item: its detail() brings the videos as episodes[] and the ficha renders
// them on the same grid.
// The active tab rides in the query (?sec=), so the browser's back walks the
// tabs and a pasted link paints the right grid; a ?sec the provider doesn't
// declare falls back to the main tab. Switching tabs never re-reads a visited
// one: the pages a section accumulated (plus the scroll) live in memory
// (lib/channelcache) — the tab paints at once, zero calls. F5 starts fresh.
// Rows may wear per-section actions (mutations): when the active apartado
// declares them and the plugin serves the endpoint, each tile offers the
// action (button for one, menu for several) behind a light confirmation; the
// house paints the icon (removals the minus, like/watch-later their clear
// glyph — lib/mutate). A verified removal takes the row out in place and
// retires the section's cache; a verified addition keeps the row (the video
// doesn't leave the list because you liked it) and retires the provider's
// family so the apartados that gained the row re-read on the next visit.
// The retired cache MANDATES over the optimistic goodbye (owner, 19-dic):
// the next visit re-reads the plugin, so a plugin that said verified:true
// but still lists the row gets painted back into reality — the grid lies for
// one view at most, the bank never. No path takes a row out without an
// explicit verified:true. The ficha of an item opened from here wears the
// same declared actions. A row without a date paints no date: nothing is
// invented.
import { computed, nextTick, onBeforeUnmount, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarCrumb } from '../lib/toolbar'
import { gsettings } from '../lib/settings'
import { fichaQuery } from '../lib/pluginficha'
import { mainSection, nextOffset } from '../lib/pluginhub'
import { tileFrom, uniqueTileKeys } from '../lib/tiles'
import { cacheKey, sectionCache } from '../lib/channelcache'
import { canUnsubscribe, unsubscribeChannel, unsubMessage,
         invalidateSections, onUnsubscribed } from '../lib/unsub'
import { canMutate, mutateSectionItem, mutateMessage, houseIcon,
         mutationTakesRowOut, invalidateSection, onMutated } from '../lib/mutate'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'
import TileGrid from '../components/TileGrid.vue'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const pluginId = computed(() => String(route.params.pluginId || ''))
const provider = computed(() => String(route.params.provider || ''))
const sec = computed(() => String(route.query.sec || ''))

const sections = ref([])
const title = ref('')
const loading = ref(true)
const error = ref('')

const items = ref([])
const itemsLoading = ref(false)
const itemsError = ref('')
const more = ref(false)
const fetched = ref(0)
const loadingMore = ref(false)
const failed = ref(false)   // a page blew up: the auto-loader retires to a retry
const pdetail = ref(null)

// «Dejar de seguir» per row: the action rides a channel row (ch: ref) of a
// plugin that serves the endpoint. Destructive — it mutates the owner's real
// account — so the row button opens an explicit confirmation, never a
// one-click. The same honesty covers the declared section mutations below.
const unsubOk = ref(false)
const unsubAsk = ref(null)   // { ref, name } while the confirmation is open
const unsubBusy = ref(false)
// per-section row actions (quitar de Ver más tarde, unlike…): the plugin
// serves POST <router>/section/mutate and the active apartado declares its
// mutations (the core already stripped the promise if the route isn't there)
const mutateOk = ref(false)
const mutAsk = ref(null)     // { section, ref, title, action, label, confirm }
const mutBusy = ref(false)
watch(pluginId, async (id) => {
  unsubOk.value = await canUnsubscribe(id).catch(() => false)
  mutateOk.value = await canMutate(id).catch(() => false)
}, { immediate: true })

const secTitle = computed(
  () => sections.value.find((s) => s.id === sec.value)?.title || sec.value)
// the actions the ACTIVE apartado declares, once the plugin proved the
// endpoint: one action is a button on every tile, several are a menu
const currentMutations = computed(() => {
  if (!mutateOk.value) return []
  const s = sections.value.find((x) => x.id === sec.value)
  return (s?.mutations || []).filter((m) => m && m.action)
})
// the chip under the action stays dark for additions (a like is not a
// goodbye): red hover only when the apartado's actions actually remove rows
function mutClass(ms) {
  return ms.some(mutationTakesRowOut) ? 'tile-action' : 'tile-action tile-add'
}
// the items on the one tile shape: channel · date · views, each part only
// when the plugin announces it. The keys are the refs (uniqueTileKeys):
// when a goodbye or a mutation takes a row out, the tiles that stay keep
// their keys and slide up into the gap instead of remounting
const tiles = computed(() => {
  const keys = uniqueTileKeys(items.value)
  return items.value.map((it, i) => ({
    ...tileFrom(it, {
      locale: locale.value, dayBefore: t('channel.dayBefore'),
      viewsLabel: (n) => t('channel.viewsN', { n }),
    }),
    key: keys[i],
  }))
})

// the toolbar crumb is ours while we're the view: set it on every change and
// erase it on unmount only if it's still ours (the house pattern)
let myCrumb = ''
function setCrumb() {
  myCrumb = toolbarCrumb.value = sec.value
    ? `${title.value} · ${secTitle.value}` : title.value
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [d, plugins] = await Promise.all([
      api.get(`/api/plugins/${pluginId.value}/sections`,
              { provider: provider.value }),
      api.get('/api/plugins').catch(() => []),
    ])
    sections.value = d.sections || []
    const me = (plugins || []).flatMap((p) => p.providers_detail || [])
                 .find((pr) => pr.id === provider.value)
    title.value = me?.title || provider.value
    // the landing tab: ?sec wins while it's a declared apartado; a missing or
    // stale one falls to the provider's main (first when nobody declares) —
    // replace, not push: the way back still leaves the view, it doesn't
    // walk through a URL that doesn't exist
    if (!sections.value.some((s) => s.id === sec.value)) {
      const main = mainSection(sections.value)
      router.replace(main ? { query: { sec: main } } : { query: {} })
    }
    setCrumb()
  } catch (e) {
    sections.value = []
    error.value = e.message || String(e)
  } finally {
    loading.value = false
  }
}

// --- the section's memory: pages + scroll, keyed by apartado --------------
// Same deal as the channel card: the cache IS the answer on the way back —
// no network, no bar, the scroll lands where the user left it. It's also
// what makes a tab switch cheap: a visited tab paints from memory, zero
// calls. F5 starts fresh because the cache dies with the page.
let shownKey = ''   // the apartado this instance is showing (scroll bank)
let offUnsub = null // the 'vass:unsubscribed' listener's way out
let offMut = null   // the 'vass:mutated' listener's way out

function snapshot(scroll) {
  return { items: items.value, fetched: fetched.value,
           more: more.value, scroll }
}
// The bank only speaks for sections that are still in it: a mutation or a
// goodbye RETIRED the section's memory on purpose, and re-banking the
// corrected rows would resurrect a memory the account may contradict (the
// owner, 19-dic: la cache invalidada manda sobre la quita optimista — the
// next visit re-reads the plugin and reality paints, lie or no lie).
function store() {   // the pages changed: the banked scroll comes along
  if (!shownKey) return
  const hit = sectionCache.get(shownKey)
  if (hit) sectionCache.put(shownKey, snapshot(hit.data.scroll || 0))
}
// a confirmed goodbye or mutation takes the row out of the grid NOW (the
// account said it's gone, showing it would be the other lie) but leaves the
// section retired: the grid is the optimistic face, the re-read is the truth
function removeRow(ref) {
  const kept = items.value.filter((it) => it.ref !== ref)
  if (kept.length === items.value.length) return
  items.value = kept
  store()
}
function bank() {    // leaving the apartado: the scroll goes with the pages
  if (!shownKey) return
  const hit = sectionCache.get(shownKey)
  if (hit) hit.data.scroll = window.scrollY
  // never creates: a retired apartado stays retired until a real re-read
}
async function restoreScroll(y) {
  await nextTick()
  requestAnimationFrame(() => window.scrollTo(0, y))
}

async function loadItems() {
  if (!sec.value) return
  shownKey = cacheKey(pluginId.value, provider.value, sec.value)
  const hit = sectionCache.get(shownKey)
  if (hit) {
    items.value = hit.data.items
    fetched.value = hit.data.fetched
    more.value = hit.data.more
    failed.value = false
    itemsError.value = ''
    if (hit.data.scroll > 0) {
      restoreScroll(hit.data.scroll)
      hit.data.scroll = 0   // consumed: a later visit starts at the top
    }
    return
  }
  itemsLoading.value = true
  itemsError.value = ''
  items.value = []
  fetched.value = 0
  more.value = false
  failed.value = false
  try {
    const d = await api.get(`/api/plugins/${pluginId.value}/section`,
                            { provider: provider.value, id: sec.value,
                              limit: 60, offset: 0 })
    items.value = d.items || []
    fetched.value = nextOffset(d)
    more.value = !!d.more
    // the fresh reality goes to the bank: this is the only place a section's
    // memory is born (store() and bank() only keep it alive, never resurrect)
    sectionCache.put(shownKey, snapshot(0))
  } catch (e) {
    itemsError.value = e.message || String(e)
  } finally {
    itemsLoading.value = false
  }
}

// The next page, asked by the grid's sentinel as its foot comes into view.
// Pacing is honest, same rules as the channel: a page that arrives empty
// ends the section even while `more` keeps promising (a lying promise must
// not mean hammering the plugin), and a page that fails retires the
// auto-loader to the manual retry button.
async function loadMore() {
  if (loadingMore.value || itemsLoading.value || !sec.value) return
  loadingMore.value = true
  itemsError.value = ''
  try {
    const d = await api.get(`/api/plugins/${pluginId.value}/section`,
                            { provider: provider.value, id: sec.value,
                              limit: 60, offset: fetched.value })
    const got = d.items || []
    const have = new Set(items.value.map((it) => it.ref))
    items.value = [...items.value, ...got.filter((it) => !have.has(it.ref))]
    fetched.value = nextOffset(d)
    more.value = !!d.more && got.length > 0
    failed.value = false
    store()
  } catch (e) {
    failed.value = true
    itemsError.value = e.message || String(e)
  } finally {
    loadingMore.value = false
  }
}

function goSection(id) {
  if (id && id !== sec.value) router.push({ query: { sec: id } })
}

watch(sec, (v) => {
  bank()          // leaving the old apartado: its scroll goes with its pages
  setCrumb()
  if (v) loadItems()
})

function play(it) {
  // the usual ficha, page or popup by the global movieDetail setting — the
  // hub item is just another plugin item (ref opaque, detail() fills the rest;
  // a playlist's detail() brings its videos and the grid renders them). The
  // apartado's declared actions ride with the card: the ficha is where the
  // user decides to like or save for later, so it wears the same actions the
  // tile wears (same endpoint, same confirmation, same honest answers).
  const ctx = currentMutations.value.length
    ? { section: sec.value, mutations: currentMutations.value } : null
  if (gsettings.value.movieDetail !== 'popup')
    return router.push({ path: `/plugin-ficha/${pluginId.value}/${provider.value}`,
                         query: fichaQuery(it, ctx) })
  pdetail.value = { item: it, provider: provider.value, pluginId: pluginId.value,
                    section: ctx?.section || '', mutations: ctx?.mutations || [] }
}

function askUnsub(raw) {
  unsubAsk.value = { ref: raw.ref, name: raw.title || raw.ref }
}

// the confirmation's hand: one channel to the plugin's endpoint. A verified
// goodbye drops the account's cached pages (this section re-reads on the
// next visit, the rest of the account's sections too — reality decides who
// is gone); an error shows the plugin's reason and leaves every cache
// exactly as it was.
async function doUnsub() {
  if (!unsubAsk.value) return
  unsubBusy.value = true
  try {
    const res = await unsubscribeChannel(pluginId.value, unsubAsk.value.ref)
    const m = unsubMessage(res)
    invalidateSections(pluginId.value, provider.value)
    if (m.confirmed) removeRow(unsubAsk.value.ref)
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t(m.key, { name: res?.name || unsubAsk.value.name }) }))
    unsubAsk.value = null
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally {
    unsubBusy.value = false
  }
}

function askMutate(raw, m) {
  mutAsk.value = { section: sec.value, ref: raw.ref,
                   title: raw.title || raw.ref, action: m.action,
                   label: m.label || m.action, confirm: m.confirm || '',
                   removes: mutationTakesRowOut(m) }
}

// the confirmation's hand for a declared row action: one row, one action,
// the plugin's own endpoint. A verified REMOVAL retires the section's cached
// pages and takes the row out in place (no reload, the count walks down —
// same choreography as the unsubscribe goodbye); a verified ADDITION keeps
// the row and retires the provider's whole family (the apartados that now
// list the row — Me gusta, Ver más tarde — re-read on the next visit).
// false/null says so honestly; an error shows the plugin's reason and
// touches no cache.
async function doMutate() {
  if (!mutAsk.value) return
  mutBusy.value = true
  const a = mutAsk.value
  try {
    const res = await mutateSectionItem(pluginId.value, a)
    const m = mutateMessage(res)
    if (m.confirmed && a.removes) {
      invalidateSection(pluginId.value, provider.value, a.section)
      if (a.section === sec.value) removeRow(a.ref)
    } else if (m.confirmed) {
      invalidateSections(pluginId.value, provider.value)
    }
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t(m.key, { name: a.title }) }))
    mutAsk.value = null
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally {
    mutBusy.value = false
  }
}

onMounted(() => {
  // the apartado paints first (a cache hit paints synchronously, so the
  // browser's own scroll restoration finds a tall page); the tab list and
  // the provider title are the crumb's business, not the grid's
  if (sec.value) loadItems()
  load()
  // a card opened from this grid (popup mode) announces its goodbye: the
  // row on screen goes with it, the cache was already invalidated by the card
  offUnsub = onUnsubscribed((e) => {
    const d = e.detail || {}
    if (d.pluginId !== pluginId.value || d.provider !== provider.value) return
    if (d.verified) removeRow(d.ref)
  })
  // the same for a declared action done from the card: a verified removal
  // takes the row out here too (the card already retired the right cache);
  // an addition leaves the grid alone — the row never left the list
  offMut = onMutated((e) => {
    const d = e.detail || {}
    if (d.pluginId !== pluginId.value || d.provider !== provider.value) return
    if (d.verified && d.removes && d.section === sec.value) removeRow(d.ref)
  })
})
// bank on BEFORE unmount: by unmounted the page we navigate to has already
// scrolled itself to the top, and the scroll we would save is a lie of zero
onBeforeUnmount(bank)
onUnmounted(() => {
  if (offUnsub) offUnsub()
  if (offMut) offMut()
  if (myCrumb && toolbarCrumb.value === myCrumb) toolbarCrumb.value = ''
})
</script>

<template>
  <div>
    <v-progress-linear v-if="loading || itemsLoading" indeterminate color="primary" />

    <!-- the apartados didn't load (or the provider stopped declaring them):
         say so and hand the way home, never a silent half-grid -->
    <div v-if="error" class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ error }}
      <div class="mt-3">
        <v-btn size="small" variant="tonal" color="primary"
               @click="router.push('/')">{{ t('common.home') }}</v-btn>
      </div>
    </div>

    <template v-else>
      <!-- the plugin's own name and the live count: no back arrow — this view
           IS the root of the plugin (the sidebar entry is the parent, owner
           19-dic); the header crumb «Plugins · YouTube · apartado» is the
           crumb, plain text, never a door -->
      <div class="d-flex align-center" style="gap: 6px">
        <span class="text-subtitle-1">{{ title }}</span>
        <!-- the count of what the grid holds: it walks with the pages and
             goes down the moment a goodbye or a mutation takes a row out
             (the same live count the channel card wears beside its episodes) -->
        <span v-if="items.length" class="text-caption text-medium-emphasis sec-count">
          · {{ items.length }}
        </span>
      </div>

      <!-- one tab per apartado, in the declared order; the active one is the
           ?sec of the URL, so the browser's back walks the tabs. The bar only
           mounts once ?sec names a declared apartado: v-tabs would otherwise
           «correct» an empty or stale value to the first tab and push it over
           the landing (the main tab must win, not the first one) -->
      <v-tabs v-if="sections.some((s) => s.id === sec)" :model-value="sec"
              density="compact" class="sec-tabs mb-1" slider-color="primary"
              @update:model-value="goSection">
        <v-tab v-for="s in sections" :key="s.id" :value="s.id">
          {{ s.title || s.id }}
        </v-tab>
      </v-tabs>

      <div v-if="!sections.length && !loading"
           class="text-body-2 text-medium-emphasis mt-8 text-center">
        {{ t('pluginsHub.noSections') }}
        <div class="mt-3">
          <v-btn size="small" variant="tonal" color="primary"
                 @click="router.push('/')">{{ t('common.home') }}</v-btn>
        </div>
      </div>

      <!-- the items of the active apartado — the channel grid, with its
           infinite scroll and its round-trip memory -->
      <template v-else-if="sec">
        <div v-if="itemsError" class="text-body-2 text-error mb-3">{{ itemsError }}</div>
        <TileGrid :items="tiles" :more="more" :loading="loadingMore" :failed="failed"
                  @tile="play($event.raw)" @load-page="loadMore">
          <template #tile-actions="{ item }">
            <!-- a channel row of a plugin that serves unsubscribe gets its
                 door out; a video row (yt:, pl:…) never wears it -->
            <v-btn v-if="unsubOk && (item.raw?.ref || '').startsWith('ch:')"
                   icon size="x-small" class="tile-action"
                   :title="t('unsub.button')" @click.stop="askUnsub(item.raw)">
              <v-icon size="14">mdi-account-minus-outline</v-icon>
            </v-btn>
            <!-- the actions the apartado declares: one is a button, several
                 are a menu; both confirm before touching the account. The
                 house paints the icon: every removal a minus, like and watch
                 later their clear glyphs (the plugin's own icon only speaks
                 for actions the house doesn't name) -->
            <v-btn v-if="currentMutations.length === 1"
                   icon size="x-small" :class="mutClass(currentMutations)"
                   :title="currentMutations[0].label || t('mutate.action')"
                   @click.stop="askMutate(item.raw, currentMutations[0])">
              <v-icon size="14">{{ houseIcon(currentMutations[0]) }}</v-icon>
            </v-btn>
            <v-menu v-else-if="currentMutations.length > 1"
                    :offset="8" location="bottom end">
              <template #activator="{ props }">
                <v-btn v-bind="props" icon size="x-small" :class="mutClass(currentMutations)"
                       :title="t('mutate.action')" @click.stop>
                  <v-icon size="14">mdi-dots-horizontal</v-icon>
                </v-btn>
              </template>
              <v-list density="compact">
                <v-list-item v-for="m in currentMutations" :key="m.action"
                             :prepend-icon="houseIcon(m)"
                             :title="m.label || m.action"
                             @click.stop="askMutate(item.raw, m)" />
              </v-list>
            </v-menu>
          </template>
        </TileGrid>
        <div v-if="!itemsLoading && !items.length && !itemsError && !loading"
             class="text-body-2 text-medium-emphasis mt-8 text-center">
          {{ t('browse.empty') }}
        </div>
      </template>
    </template>

    <PluginDetailDialog :open="!!pdetail" :item="pdetail?.item"
                        :provider="pdetail?.provider" :plugin-id="pdetail?.pluginId"
                        :section="pdetail?.section" :mutations="pdetail?.mutations"
                        @update:open="pdetail = null" />

    <!-- explicit confirmation: this mutates the owner's real account -->
    <v-dialog v-model="unsubAsk" max-width="400">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">
          {{ t('unsub.confirmTitle', { name: unsubAsk?.name || '' }) }}
        </v-card-title>
        <v-card-text class="text-body-2">{{ t('unsub.confirmBody') }}</v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" :disabled="unsubBusy" @click="unsubAsk = null">
            {{ t('common.cancel') }}
          </v-btn>
          <v-btn color="error" :loading="unsubBusy" @click="doUnsub">
            {{ t('unsub.button') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- light confirmation for a declared row action: the label says what
         it does, the body names the row — the account changes on confirm -->
    <v-dialog v-model="mutAsk" max-width="400">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ mutAsk?.label }}</v-card-title>
        <v-card-text class="text-body-2">
          {{ mutAsk?.confirm
             || t('mutate.confirmBody', { name: mutAsk?.title || '' }) }}
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" :disabled="mutBusy" @click="mutAsk = null">
            {{ t('common.cancel') }}
          </v-btn>
          <v-btn :color="mutAsk?.removes ? 'error' : 'primary'" :loading="mutBusy"
                 @click="doMutate">
            {{ t('mutate.confirm') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
/* the row's way out rides the thumb on a dark chip: readable over any
   avatar, and red on touch so it reads as the destructive hand */
.tile-action { background: rgba(0, 0, 0, 0.66); color: #fff; opacity: 1; }
.tile-action:hover { background: rgba(198, 40, 40, 0.92); }
/* an addition (like, watch later) is not a goodbye: the chip stays dark */
.tile-add:hover { background: rgba(0, 0, 0, 0.82); }
.sec-tabs { margin-left: -12px; margin-right: -12px; }
</style>
