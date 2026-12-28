<script setup>
// Grid of a browsable plugin provider (the extra source in Browse): the
// provider supplies browse(), we only render items {ref,title,poster…} and on
// click playback goes through the target kind='plugin'. No special treatment
// per provider: whatever comes along works just like tve_live. The paging UX
// is the house's (owner, 19-dic): the sentinel chains the next browse() page
// as the foot comes into view — the «load more» button is only the fallback
// (no observer, or a failed page asking for a deliberate retry).
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import { gsettings } from '../lib/settings'
import { fichaQuery } from '../lib/pluginficha'
import { mainSection } from '../lib/pluginhub'
import { freshItems, pageMore, showFallbackButton, withTimeout } from '../lib/mixgrid'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const provider = computed(() => route.params.provider)

const title = ref('')
const me = ref({ detail: false, pluginId: '' })   // provider detail card (if any)
const pdetail = ref(null)
const sections = ref([])         // the provider's apartados (tabs), [] if none
const sec = ref('')              // the apartado being shown ('' = search mode)
const items = ref([])
const loading = ref(false)
const more = ref(false)          // the provider paginates and the page came back full
const loadingMore = ref(false)
const failed = ref(false)        // a page blew up: the button returns as retry
const fetched = ref(0)           // raw items received: the real offset
const q = ref('')
const broken = ref(new Set())
const snackbar = ref({ show: false, text: '' })
const sentinel = ref(null)
const ioOk = typeof IntersectionObserver !== 'undefined'
const PLUGIN_TIMEOUT = 8000
let loadGen = 0                  // counts load() calls: discards orphan pages
function toast(text) { snackbar.value = { show: true, text } }

const idOf = (it, i) => `${it.ref}-${i}`

function subFor(it) {
  if (it.live) return it.epg?.now?.titulo || it.channel || t('search.live')
  return [it.program, it.program_type].filter(Boolean).join(' • ')
}

function browsePage(offset) {
  // a live query always means the provider's own search; without one, the
  // apartado under the tabs answers the page (when the provider declares
  // apartados at all — a provider without them keeps the flat browse grid)
  if (sec.value && !q.value.trim()) {
    return api.get(`/api/plugins/${me.value.pluginId}/section`,
                   { provider: provider.value, id: sec.value,
                     limit: 100, offset })
  }
  return api.get(`/api/plugins/browse/${encodeURIComponent(provider.value)}`
    + `?q=${encodeURIComponent(q.value.trim())}&limit=100&offset=${offset}`)
}

async function load() {
  const gen = ++loadGen
  loading.value = true
  failed.value = false
  try {
    const d = await browsePage(0)
    if (gen !== loadGen) return
    items.value = d.items || []
    fetched.value = (d.items || []).length
    more.value = !!d.more
  } catch (e) {
    if (gen !== loadGen) return
    items.value = []
    more.value = false
    toast(e.message || String(e))
  } finally {
    if (gen === loadGen) { loading.value = false; pump(gen) }
  }
}

// the next browse() page, asked by the sentinel as the foot comes into view
// (the provider paginates by offset when it supports it; the backend knows
// and reports it in `more`). Honest pacing: an empty page ends the provider
// even while `more` promises, and a failed page retires the auto-loader to
// the manual retry button — hammering a plugin that just answered an error
// is not pacing.
async function loadMore(auto = true) {
  if (loadingMore.value || loading.value || !more.value) return
  if (auto && failed.value) return
  failed.value = false
  const gen = loadGen
  loadingMore.value = true
  try {
    const d = await withTimeout(browsePage(fetched.value), PLUGIN_TIMEOUT)
    if (gen !== loadGen) return        // the grid restarted: this page is orphan
    const got = d.items || []
    const fresh = freshItems(items.value, got, (it) => it.ref)
    fetched.value += got.length
    items.value = [...items.value, ...fresh]
    more.value = pageMore(d, got.length)
  } catch (e) {
    failed.value = true
    toast(e.message || String(e))
  } finally {
    loadingMore.value = false
    pump(gen)
  }
}

// the sentinel is still within reach after a page (short provider, tall
// screen): chain the next round without waiting for a scroll event that
// will never come — the observer only speaks on a change of intersection
function pump(gen) {
  if (gen !== loadGen || loading.value || loadingMore.value || !more.value) return
  const el = sentinel.value
  if (el && el.getBoundingClientRect().top <= window.innerHeight + 600) loadMore()
}

let io = null

let deb = null
watch(q, () => { clearTimeout(deb); deb = setTimeout(load, 400) })
// an apartado switch is a new grid: same generation guard, same pacing
watch(sec, () => { if (!q.value.trim()) load() })

function play(it) {
  // every item gets the card (Play-on with the screen chooser): page or
  // popup follows the global movieDetail setting, like Plex movies; a
  // provider without detail() gets the card built from the row itself
  if (gsettings.value.movieDetail !== 'popup')
    return router.push({ path: `/plugin-ficha/${me.value.pluginId}/${provider.value}`,
                         query: fichaQuery(it) })
  pdetail.value = { item: it, provider: provider.value, pluginId: me.value.pluginId }
}

let myMenu = null
let myCrumb = ''
let disposed = false
// shelves warm in the background (va-nfl builds them all after the sign-in,
// va-movistar builds one per first visit): while a tab lacks its number,
// re-read the declaration every so often — the counts arrive as the shelves
// are born. Only the numbers update: the tab the reader picked stays put
async function pollCounts() {
  for (let i = 0; i < 30 && !disposed; i++) {
    if (sections.value.every((s) => s.count)) return
    await new Promise((r) => setTimeout(r, 10000))
    if (disposed || sections.value.every((s) => s.count)) return
    const d = await api.get(`/api/plugins/${me.value.pluginId}/sections`,
                            { provider: provider.value }).catch(() => null)
    if (!d || disposed) return
    const fresh = d.sections || []
    sections.value = sections.value.map((s) => ({
      ...s, count: fresh.find((f) => f.id === s.id)?.count,
    }))
  }
}
onMounted(async () => {
  // the title comes from the same sources list (kind=plugin) that brought us here
  const browsable = await api.get('/api/browse').catch(() => [])
  const me2 = browsable.find((r) => r.kind === 'plugin' && r.id === provider.value)
  title.value = me2?.title || provider.value
  me.value = { detail: !!me2?.detail, pluginId: me2?.plugin_id || '' }
  // the apartados this provider fills (the same declaration the Plugins tab
  // reads): with them the grid wears tabs and each one carries its count —
  // the number of titles VA holds there, once the shelf exists. The landing
  // is the provider's main apartado, the contract's one rule for tabs.
  if (me.value.pluginId) {
    const d = await api.get(`/api/plugins/${me.value.pluginId}/sections`,
                            { provider: provider.value }).catch(() => null)
    sections.value = (d && d.sections) || []
    sec.value = mainSection(sections.value)
    pollCounts()
  }
  myCrumb = title.value
  if (!disposed) toolbarCrumb.value = myCrumb
  await load()
  await nextTick()
  io = new IntersectionObserver((entries) => {
    if (entries[0].isIntersecting) loadMore()
  }, { rootMargin: '600px 0px' })
  if (sentinel.value) io.observe(sentinel.value)
})
onUnmounted(() => {
  disposed = true
  io?.disconnect()
  clearTimeout(deb)
  if (toolbarMenu.value === myMenu) toolbarMenu.value = null
  if (toolbarCrumb.value === myCrumb) toolbarCrumb.value = ''
})
</script>

<template>
  <div>
    <v-snackbar v-model="snackbar.show" timeout="3000" location="bottom right"
                timer="#1e7d37">
      <div class="d-flex align-center" style="gap: 8px">
        <v-icon size="18">mdi-information-outline</v-icon>
        <span>{{ snackbar.text }}</span>
      </div>
    </v-snackbar>

    <v-tabs v-if="sections.length" v-model="sec" density="compact"
            class="mb-3" color="primary" slider-color="primary">
      <v-tab v-for="s in sections" :key="s.id" :value="s.id" class="text-none"
             @click="q = ''">
        {{ s.title }}
        <span v-if="s.count" class="sec-count">{{ s.count.toLocaleString() }}</span>
      </v-tab>
    </v-tabs>

    <v-text-field v-model="q" density="compact" variant="outlined" hide-details
                  class="mb-4" :placeholder="t('search.placeholder')"
                  prepend-inner-icon="mdi-magnify" clearable />

    <v-progress-linear v-if="loading" indeterminate color="primary" class="mb-2" />

    <div class="tiles">
      <div v-for="(it, i) in items" :key="idOf(it, i)" class="tile" @click="play(it)">
        <div class="tile-img" :class="it.live ? 'wide' : 'tall'">
          <img v-if="it.poster && !broken.has(idOf(it, i))" :src="it.poster"
               loading="lazy" :alt="it.title" @error="broken.add(idOf(it, i))" />
          <div v-else class="tile-fallback">
            <v-icon size="44" color="#6d6d6d">mdi-television-classic</v-icon>
          </div>
          <div v-if="it.live" class="tile-live">{{ t('search.live') }}</div>
        </div>
        <div class="tile-title text-truncate">{{ it.title }}</div>
        <div class="tile-sub text-truncate">{{ subFor(it) }}</div>
      </div>
    </div>

    <div v-if="!loading && !items.length"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.empty') }}
    </div>

    <!-- infinite scroll: the foot of the grid asks for the next page -->
    <div ref="sentinel" class="sentinel">
      <v-progress-linear v-if="loadingMore && items.length" indeterminate color="primary" />
    </div>

    <!-- the fallback only (no observer, or a page that failed): the house
         scrolls by itself — «load more» is not the way (owner, 19-dic) -->
    <div v-if="showFallbackButton({ more, failed, ioOk }) && !loading" class="text-center mt-6">
      <v-btn variant="tonal" color="primary" :loading="loadingMore"
             @click="loadMore(false)">
        {{ t('browse.loadMore') }}
      </v-btn>
    </div>

    <PluginDetailDialog :open="!!pdetail" :item="pdetail?.item"
                        :provider="pdetail?.provider" :plugin-id="pdetail?.pluginId"
                        @update:open="pdetail = null" />
  </div>
</template>

<style scoped>
.sec-count {
  margin-left: 6px;
  opacity: 0.55;
  font-size: 0.78em;
  font-variant-numeric: tabular-nums;
}
.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(180px, 46vw), 1fr));
  gap: 22px 16px;
}
.tile { cursor: pointer; min-width: 0; }
.tile-img {
  position: relative;
  border-radius: 10px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  border: 1px solid rgba(var(--v-theme-on-surface), 0.08);
  transition: transform 0.15s, box-shadow 0.15s;
}
.tile-img.tall { aspect-ratio: 2 / 3; }
.tile-img.wide { aspect-ratio: 16 / 9; }
.tile:hover .tile-img {
  transform: translateY(-2px);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.tile-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.tile-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
}
.tile-live {
  position: absolute; top: 8px; left: 8px;
  font-size: 10px; font-weight: 700; letter-spacing: 0.06em;
  background: #c62828; color: #fff; padding: 2px 6px; border-radius: 4px;
}
.tile-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
/* foot of the grid: the invisible strip that triggers the next page */
.sentinel { height: 24px; margin-top: 12px; }
.tile-sub {
  font-size: 11.5px; line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.62);
}
</style>
