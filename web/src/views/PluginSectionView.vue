<script setup>
// The view a hub card opens: the provider's apartados (sections()), and from
// one of them its items (section()). Items ride the ONE grid every plugin
// list wears — the channel grid (owner, lot 4: Suscripciones, Ver más tarde,
// Historial… render «como el grid de canal»: 16:9 thumbs with title, date
// and views, never a narrow list) — and a click opens the usual full-screen
// ficha (or the popup when movieDetail says so); the hub never plays blind.
// A playlist is just another item: its detail() brings the videos as
// episodes[] and the ficha renders them on the same grid.
// The selected apartado rides in the query (?sec=), so the browser's back
// returns to the list of apartados and a pasted link paints the right grid.
// Paging is the grid's infinite scroll, and the pages a section accumulated
// (plus the scroll) live in memory (lib/channelcache): back from a video
// paints at once where the user left it — «Ver más tarde» never reloads from
// zero. A row without a date paints no date: nothing is invented.
import { computed, nextTick, onBeforeUnmount, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarCrumb } from '../lib/toolbar'
import { gsettings } from '../lib/settings'
import { fichaQuery } from '../lib/pluginficha'
import { nextOffset } from '../lib/pluginhub'
import { tileFrom, uniqueTileKeys } from '../lib/tiles'
import { cacheKey, sectionCache } from '../lib/channelcache'
import { canUnsubscribe, unsubscribeChannel, unsubMessage,
         invalidateSections, onUnsubscribed } from '../lib/unsub'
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
// account — so the row button opens an explicit confirmation, never a one-click.
const unsubOk = ref(false)
const unsubAsk = ref(null)   // { ref, name } while the confirmation is open
const unsubBusy = ref(false)
watch(pluginId, async (id) => {
  unsubOk.value = await canUnsubscribe(id).catch(() => false)
}, { immediate: true })

const secTitle = computed(
  () => sections.value.find((s) => s.id === sec.value)?.title || sec.value)
// the items on the one tile shape: channel · date · views, each part only
// when the plugin announces it. The keys are the refs (uniqueTileKeys):
// when a goodbye takes a row out, the tiles that stay keep their keys and
// slide up into the gap instead of remounting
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
// no network, no bar, the scroll lands where the user left it. F5 starts
// fresh because the cache dies with the page.
let shownKey = ''   // the apartado this instance is showing (scroll bank)
let offUnsub = null // the 'vass:unsubscribed' listener's way out

function snapshot(scroll) {
  return { items: items.value, fetched: fetched.value,
           more: more.value, scroll }
}
function store() {   // the pages changed: the banked scroll comes along
  if (!shownKey) return
  const hit = sectionCache.get(shownKey)
  sectionCache.put(shownKey, snapshot(hit?.data?.scroll || 0))
}
// a confirmed goodbye takes the row out of the grid now, and the section's
// memory keeps it out: the channel is gone from the account, the cache that
// still shows it would be a lie (the card route announces the same event)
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
  else if (items.value.length) sectionCache.put(shownKey, snapshot(window.scrollY))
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
    store()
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

function openSection(s) {
  router.push({ query: { sec: s.id } })
}
function backToSections() {
  if (window.history.state?.back) router.push({ query: {} })
  else router.push(`/plugins/${pluginId.value}/${provider.value}`)
}

watch(sec, (v) => {
  bank()          // leaving the old apartado: its scroll goes with its pages
  setCrumb()
  if (v) loadItems()
})

function play(it) {
  // the usual ficha, page or popup by the global movieDetail setting — the
  // hub item is just another plugin item (ref opaque, detail() fills the rest;
  // a playlist's detail() brings its videos and the grid renders them)
  if (gsettings.value.movieDetail !== 'popup')
    return router.push({ path: `/plugin-ficha/${pluginId.value}/${provider.value}`,
                         query: fichaQuery(it) })
  pdetail.value = { item: it, provider: provider.value, pluginId: pluginId.value }
}

function askUnsub(raw) {
  unsubAsk.value = { ref: raw.ref, name: raw.title || raw.ref }
}

// the confirmation's hand: one channel to the plugin's endpoint. A verified
// goodbye drops the cached pages (this section re-saves its corrected rows,
// the rest of the account's sections re-read on the next visit); an error
// shows the plugin's reason and leaves every cache exactly as it was.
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

onMounted(() => {
  // the apartado paints first (a cache hit paints synchronously, so the
  // browser's own scroll restoration finds a tall page); the apartados list
  // and the provider title are the crumb's business, not the grid's
  if (sec.value) loadItems()
  load()
  // a card opened from this grid (popup mode) announces its goodbye: the
  // row on screen goes with it, the cache was already invalidated by the card
  offUnsub = onUnsubscribed((e) => {
    const d = e.detail || {}
    if (d.pluginId !== pluginId.value || d.provider !== provider.value) return
    if (d.verified) removeRow(d.ref)
  })
})
// bank on BEFORE unmount: by unmounted the page we navigate to has already
// scrolled itself to the top, and the scroll we would save is a lie of zero
onBeforeUnmount(bank)
onUnmounted(() => {
  if (offUnsub) offUnsub()
  if (myCrumb && toolbarCrumb.value === myCrumb) toolbarCrumb.value = ''
})
</script>

<template>
  <div>
    <v-progress-linear v-if="loading || itemsLoading" indeterminate color="primary" />

    <!-- the apartado didn't load (or the provider stopped declaring it):
         say so and hand the way back, never a silent half-grid -->
    <div v-if="error" class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ error }}
      <div class="mt-3">
        <v-btn size="small" variant="tonal" color="primary"
               @click="router.push('/plugins')">{{ t('pluginsHub.back') }}</v-btn>
      </div>
    </div>

    <!-- level 1: the apartados -->
    <template v-else-if="!sec">
      <div v-if="sections.length" class="rows">
        <div v-for="s in sections" :key="s.id" class="sec-row" @click="openSection(s)">
          <v-avatar color="surface-variant" size="36">
            <v-icon size="18">{{ s.icon || 'mdi-play-box-multiple-outline' }}</v-icon>
          </v-avatar>
          <div class="row-text">
            <div class="row-title">{{ s.title || s.id }}</div>
          </div>
          <v-spacer />
          <v-icon size="18" class="text-medium-emphasis">mdi-chevron-right</v-icon>
        </div>
      </div>
      <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
        {{ t('pluginsHub.noSections') }}
        <div class="mt-3">
          <v-btn size="small" variant="tonal" color="primary"
                 @click="router.push('/plugins')">{{ t('pluginsHub.back') }}</v-btn>
        </div>
      </div>
    </template>

    <!-- level 2: the items of one apartado — the channel grid, with its
         infinite scroll and its round-trip memory -->
    <template v-else>
      <div class="d-flex align-center" style="gap: 6px; margin-bottom: 10px">
        <v-btn icon="mdi-arrow-left" size="small" variant="text"
               :title="t('pluginsHub.back')" @click="backToSections" />
        <span class="text-subtitle-1">{{ secTitle }}</span>
        <!-- the count of what the grid holds: it walks with the pages and
             goes down the moment a goodbye takes a row out (the same live
             count the channel card wears beside its episodes) -->
        <span v-if="items.length" class="text-caption text-medium-emphasis sec-count">
          · {{ items.length }}
        </span>
      </div>
      <div v-if="itemsError" class="text-body-2 text-error mb-3">{{ itemsError }}</div>
      <TileGrid :items="tiles" :more="more" :loading="loadingMore" :failed="failed"
                @tile="play($event.raw)" @load-page="loadMore">
        <!-- a channel row of a plugin that serves unsubscribe gets its door
             out; a video row (yt:, pl:…) never wears it -->
        <template #tile-actions="{ item }">
          <v-btn v-if="unsubOk && (item.raw?.ref || '').startsWith('ch:')"
                 icon size="x-small" class="tile-unsub"
                 :title="t('unsub.button')" @click.stop="askUnsub(item.raw)">
            <v-icon size="14">mdi-account-minus-outline</v-icon>
          </v-btn>
        </template>
      </TileGrid>
      <div v-if="!itemsLoading && !items.length && !itemsError"
           class="text-body-2 text-medium-emphasis mt-8 text-center">
        {{ t('browse.empty') }}
      </div>
    </template>

    <PluginDetailDialog :open="!!pdetail" :item="pdetail?.item"
                        :provider="pdetail?.provider" :plugin-id="pdetail?.pluginId"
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
  </div>
</template>

<style scoped>
.rows { display: flex; flex-direction: column; }
/* the row's way out rides the thumb on a dark chip: readable over any
   avatar, and red on touch so it reads as the destructive hand */
.tile-unsub { background: rgba(0, 0, 0, 0.66); color: #fff; opacity: 1; }
.tile-unsub:hover { background: rgba(198, 40, 40, 0.92); }
.sec-row {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 10px 8px;
  border-radius: 8px;
  cursor: pointer;
  min-width: 0;
}
.sec-row:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.row-text { min-width: 0; }
.row-title { font-size: 15px; }
</style>
