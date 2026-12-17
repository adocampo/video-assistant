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
import { tileFrom } from '../lib/tiles'
import { cacheKey, sectionCache } from '../lib/channelcache'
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

const secTitle = computed(
  () => sections.value.find((s) => s.id === sec.value)?.title || sec.value)
// the items on the one tile shape: channel · date · views, each part only
// when the plugin announces it
const tiles = computed(() => items.value.map((it, i) => ({
  ...tileFrom(it, {
    locale: locale.value, dayBefore: t('channel.dayBefore'),
    viewsLabel: (n) => t('channel.viewsN', { n }),
  }),
  key: `${it.ref}-${i}`,   // refs can repeat across pages: the index keeps keys unique
})))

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

function snapshot(scroll) {
  return { items: items.value, fetched: fetched.value,
           more: more.value, scroll }
}
function store() {   // the pages changed: the banked scroll comes along
  if (!shownKey) return
  const hit = sectionCache.get(shownKey)
  sectionCache.put(shownKey, snapshot(hit?.data?.scroll || 0))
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

onMounted(() => {
  // the apartado paints first (a cache hit paints synchronously, so the
  // browser's own scroll restoration finds a tall page); the apartados list
  // and the provider title are the crumb's business, not the grid's
  if (sec.value) loadItems()
  load()
})
// bank on BEFORE unmount: by unmounted the page we navigate to has already
// scrolled itself to the top, and the scroll we would save is a lie of zero
onBeforeUnmount(bank)
onUnmounted(() => {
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
      </div>
      <div v-if="itemsError" class="text-body-2 text-error mb-3">{{ itemsError }}</div>
      <TileGrid :items="tiles" :more="more" :loading="loadingMore" :failed="failed"
                @tile="play($event.raw)" @load-page="loadMore" />
      <div v-if="!itemsLoading && !items.length && !itemsError"
           class="text-body-2 text-medium-emphasis mt-8 text-center">
        {{ t('browse.empty') }}
      </div>
    </template>

    <PluginDetailDialog :open="!!pdetail" :item="pdetail?.item"
                        :provider="pdetail?.provider" :plugin-id="pdetail?.pluginId"
                        @update:open="pdetail = null" />
  </div>
</template>

<style scoped>
.rows { display: flex; flex-direction: column; }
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
