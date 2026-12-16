<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import { tmdbDate } from '../lib/dates'
import { gsettings } from '../lib/settings'
import { splitLocal } from '../lib/palette'
import { fichaQuery } from '../lib/pluginficha'
import { searchCache } from '../lib/searchcache'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
// the palette commits its query here (?q=): the page keeps existing as the
// full results screen, now grouped — Biblioteca / TV / Plugins / No lo tienes
const q = ref(String(route.query.q || ''))
const items = ref([])
const tmdb = ref([])
const searched = ref(false)
const loading = ref(false)
const detail = ref(null)
const broken = ref(new Set())
// plugins: fan-out in parallel with native Plex — each provider is a group
// with the same treatment (row with thumbnail); a slow or dead plugin neither
// slows down nor hides native results
const pluginGroups = ref([])
const pluginsLoading = ref(false)
const pdetail = ref(null)   // {item, provider, pluginId} open plugin detail dialog
const k = (r) => r.kind === 'airing'
  ? `a-${r.src_id}-${r.channel_id}-${r.start}`
  : `${r.library_id}-${r.ratingKey}`
// the guide rows live apart from the library rows: each gets its own header
const split = computed(() => splitLocal(items.value))
const library = computed(() => split.value.library)
const tv = computed(() => split.value.tv)

let deb = null
watch(q, () => {
  clearTimeout(deb)
  deb = setTimeout(run, 400)
})
// the palette can commit a new query while this page is already open
watch(() => route.query.q, (v) => {
  const s = String(v || '')
  if (s !== q.value) { q.value = s; run() }
})
onMounted(() => { if (q.value.trim()) run() })

// The answer of a query is cached (lib/searchcache): coming back from a ficha
// paints the rows at once — the search already ran and its result is right
// here. Only when the entry is old the network is asked again, in the
// background and without the loading bar: the rows swap under the user when
// the fresh answer arrives. A query never seen (or a different language)
// takes the normal path with the bar.
function paint(d) {
  items.value = d.items || []
  tmdb.value = d.tmdb || []
  pluginGroups.value = d.pluginGroups || []
}

async function run() {
  const s = q.value.trim()
  if (!s) {
    items.value = []
    tmdb.value = []
    pluginGroups.value = []
    searched.value = false
    return
  }
  const hit = searchCache.get(s, locale.value)
  if (hit) {
    paint(hit.data)
    searched.value = true
    if (!searchCache.isStale(hit)) return   // fresh: the cache IS the answer
    fetchAll(s, true)                        // old: refresh silently
    return
  }
  fetchAll(s, false)
}

async function fetchAll(s, background) {
  if (!background) loading.value = true
  try {
    const d = await api.get('/api/search', { q: s, lang: locale.value })
    if (q.value.trim() !== s) return   // meanwhile a different query was typed
    const prev = searchCache.get(s, locale.value)
    searchCache.put(s, locale.value, {
      items: d.items || [], tmdb: d.tmdb || [],
      pluginGroups: prev?.data?.pluginGroups || [],
    })
    paint(searchCache.get(s, locale.value).data)
  } catch {
    if (!background) {   // a background failure keeps what's already painted
      items.value = []
      tmdb.value = []
    }
  } finally {
    loading.value = false
    searched.value = true
  }
  runPlugins(s, background)   // doesn't block native results: groups join later
}

async function runPlugins(s, background = false) {
  if (!background) pluginGroups.value = []
  pluginsLoading.value = true
  try {
    const gs = await api.get(`/api/plugins/search?q=${encodeURIComponent(s)}&limit=8`)
    if (q.value.trim() !== s) return   // meanwhile a different query was typed
    const groups = (gs || []).filter((g) => (g.items || []).length)
    pluginGroups.value = groups
    const e = searchCache.get(s, locale.value)
    if (e) e.data.pluginGroups = groups   // the cache carries the full answer
  } catch { /* no plugins installed or all dead: nothing to add */ }
  finally { if (q.value.trim() === s) pluginsLoading.value = false }
}

function pluginSub(it) {
  if (it.live) return it.epg?.now?.titulo || it.channel || t('search.live')
  return [it.program, it.program_type].filter(Boolean).join(' • ')
}

function playP(g, it) {
  // every plugin item gets the card (the owner: no blind play from the web):
  // it carries Play-on with the screen chooser, like Plex/Dispatcharr. Page
  // or popup follows the global movieDetail setting, same as Plex movies;
  // without a provider detail() the card is built from the row itself
  // (title, thumbnail, duration, channel). Only the device's own channel
  // buttons still play straight.
  if (gsettings.value.movieDetail !== 'popup')
    return router.push({ path: `/plugin-ficha/${g.plugin_id}/${g.provider}`,
                         query: fichaQuery(it) })
  pdetail.value = { item: it, provider: g.provider, pluginId: g.plugin_id }
}

function fmtWhen(iso) {
  return new Date(iso).toLocaleString(locale.value,
    { weekday: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
function subFor(r) {
  if (r.kind === 'airing')
    return [r.channel || t('search.tv'), fmtWhen(r.start)].join(' • ')
  // the year slot carries the date at its real precision when there is one
  // (the library's full release date, a TMDB item's release_date): the
  // date replaces the bare year, never both
  const when = tmdbDate(r.originallyAvailableAt || r.release_date ||
                        r.first_air_date, locale.value) || r.year
  const bits = [r.library_title, when, fmtDuration(r.duration)]
  if (r.kind === 'episode') bits.splice(1, 0, r.grandparentTitle)
  return bits.filter(Boolean).join(' • ')
}
function open(r) {
  // the right detail page: shows go to a page (like /series), movies and
  // airings follow the global movieDetail setting (full page or popup), and
  // IPTV airings get their full-screen detail page (channel + TMDB if any)
  if (r.kind === 'airing')
    return router.push(`/airing/${r.src_id}/${r.channel_id}`
                       + `/${Math.floor(new Date(r.start).getTime() / 1000)}`)
  if (r.kind === 'show') return router.push(`/series/${r.library_id}/${r.ratingKey}`)
  if (gsettings.value.movieDetail !== 'popup')
    return router.push(`/movie/${r.library_id}/${r.ratingKey}`)
  detail.value = { libId: r.library_id, ratingKey: r.ratingKey }
}
</script>

<template>
  <div>
    <v-text-field v-model="q" :placeholder="t('search.placeholder')"
                  variant="outlined" density="compact" hide-details
                  prepend-inner-icon="mdi-magnify" clearable autofocus
                  style="max-width: 420px" />

    <v-progress-linear v-if="loading" indeterminate color="primary" class="mt-2" />

    <!-- grouped by what you're looking at: the library, the guide, the
         plugins, and what you DON'T have yet (TMDB, one card per hit) -->
    <div v-if="library.length" class="section-head mt-3">
      <v-icon size="15" class="mr-1" color="primary">mdi-database-outline</v-icon>
      <span>{{ t('search.groupLibrary') }}</span>
    </div>
    <div class="rows">
      <div v-for="r in library" :key="k(r)" class="row" @click="open(r)">
        <div class="row-thumb">
          <img v-if="r.thumb && !broken.has(k(r))" :src="imgUrl(r.library_id, r.thumb)"
               loading="lazy" :alt="r.title" @error="broken.add(k(r))" />
        </div>
        <div class="row-text">
          <div class="row-title">{{ r.title }}</div>
          <div class="row-sub">{{ subFor(r) }}</div>
        </div>
      </div>
    </div>

    <div v-if="tv.length" class="section-head mt-3">
      <v-icon size="15" class="mr-1" color="primary">mdi-television-classic</v-icon>
      <span>{{ t('search.tv') }}</span>
    </div>
    <div class="rows">
      <div v-for="r in tv" :key="k(r)" class="row" @click="open(r)">
        <div class="row-thumb">
          <img v-if="r.logo_id && !broken.has(k(r))"
               class="tv" :src="`/api/darr/${r.src_id}/logo/${r.logo_id}`"
               loading="lazy" :alt="r.channel" @error="broken.add(k(r))" />
          <v-icon v-else size="26" color="#6d6d6d">mdi-television-classic</v-icon>
        </div>
        <div class="row-text">
          <div class="row-title">{{ r.title }}</div>
          <div class="row-sub">{{ subFor(r) }}</div>
        </div>
      </div>
    </div>

    <!-- plugins: one group per provider, same row style as native results -->
    <div v-if="pluginGroups.length" class="section-head mt-3">
      <v-icon size="15" class="mr-1" color="primary">mdi-puzzle-outline</v-icon>
      <span>{{ t('search.groupPlugins') }}</span>
    </div>
    <template v-for="g in pluginGroups" :key="g.provider">
      <div class="section-sub mt-2">
        <span>{{ g.title }}</span>
      </div>
      <div class="rows">
        <div v-for="(it, i) in g.items" :key="`${g.provider}-${it.ref}-${i}`"
             class="row" @click="playP(g, it)">
          <div class="row-thumb">
            <img v-if="it.poster && !broken.has(`${g.provider}-${it.ref}`)" :src="it.poster"
                 loading="lazy" :alt="it.title"
                 @error="broken.add(`${g.provider}-${it.ref}`)" />
            <v-icon v-else size="26" color="#6d6d6d">mdi-television-classic</v-icon>
          </div>
          <div class="row-text">
            <div class="row-title">{{ it.title }}</div>
            <div class="row-sub">{{ pluginSub(it) }}</div>
          </div>
        </div>
      </div>
    </template>

    <div v-if="pluginsLoading"
         class="text-body-2 text-medium-emphasis mt-4 d-flex align-center" style="gap: 8px">
      <v-progress-circular indeterminate :size="14" :width="2" />
      {{ t('search.pluginsLoading') }}
    </div>

    <!-- what no library has: TMDB cards, already deduped against the local
         hits server-side. Each one opens the full-screen card, where the
         request goes to Seerr -->
    <div v-if="tmdb.length" class="section-head mt-3">
      <v-icon size="15" class="mr-1" color="primary">mdi-cloud-plus-outline</v-icon>
      <span>{{ t('search.groupTmdb') }}</span>
    </div>
    <div class="rows">
      <div v-for="r in tmdb" :key="`tmdb-${r.kind}-${r.tmdb_id}`" class="row"
           @click="router.push(`/tmdb/${r.kind}/${r.tmdb_id}`)">
        <div class="row-thumb">
          <img v-if="r.poster && !broken.has(`tmdb-${r.tmdb_id}`)" :src="r.poster"
               loading="lazy" :alt="r.title"
               @error="broken.add(`tmdb-${r.tmdb_id}`)" />
        </div>
        <div class="row-text">
          <div class="row-title">{{ r.title }}</div>
          <div class="row-sub">
            {{ [tmdbDate(r.release_date || r.first_air_date, locale.value) || r.year,
                t(r.kind === 'tv' ? 'nav.shows' : 'nav.movies')
            ].filter(Boolean).join(' • ') }}
          </div>
        </div>
      </div>
    </div>

    <div v-if="searched && !loading && !items.length && !pluginGroups.length && !tmdb.length"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.noResults') }}
    </div>
    <div v-else-if="!searched"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('search.hint') }}
    </div>

    <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
    <PluginDetailDialog :open="!!pdetail" :item="pdetail?.item"
                        :provider="pdetail?.provider" :plugin-id="pdetail?.pluginId"
                        @update:open="pdetail = null" />
  </div>
</template>

<style scoped>
.section-head { display: flex; align-items: center; }
.section-sub {
  font-size: 13px;
  color: rgba(var(--v-theme-on-surface), 0.62);
  padding: 0 8px;
}
.rows { display: flex; flex-direction: column; }
.row {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 6px 8px;
  border-radius: 8px;
  cursor: pointer;
  min-width: 0;
}
.row:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.row-thumb {
  width: 48px; height: 48px; flex: none;
  border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface));
}
.row-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.row-thumb img.tv { object-fit: contain; padding: 4px; }
.row-thumb .v-icon { width: 100%; height: 100%; display: flex;
  align-items: center; justify-content: center; }
.row-text { min-width: 0; }
.row-title {
  font-size: 14.5px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.row-sub {
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.62);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
</style>
