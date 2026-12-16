<script setup>
// The view a hub card opens: the provider's apartados (sections()), and from
// one of them its items (section()). Items open the usual full-screen ficha
// (or the popup when movieDetail says so) — the hub never plays blind. The
// selected apartado rides in the query (?sec=), so the browser's back returns
// to the list of apartados and a pasted link paints the right grid.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarCrumb } from '../lib/toolbar'
import { gsettings } from '../lib/settings'
import { fichaQuery } from '../lib/pluginficha'
import { nextOffset } from '../lib/pluginhub'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'

const { t } = useI18n()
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
const broken = ref(new Set())
const pdetail = ref(null)

const idOf = (it, i) => `${it.ref}-${i}`
const secTitle = computed(
  () => sections.value.find((s) => s.id === sec.value)?.title || sec.value)

// the toolbar crumb is ours while we're the view: set it on every change and
// erase it on unmount only if it's still ours (the house pattern)
let myCrumb = ''
function setCrumb() {
  myCrumb = toolbarCrumb.value = sec.value
    ? `${title.value} · ${secTitle.value}` : title.value
}

function subFor(it) {
  if (it.live) return it.epg?.now?.titulo || it.channel || t('search.live')
  return [it.program, it.program_type].filter(Boolean).join(' • ')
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

async function loadItems() {
  if (!sec.value) return
  itemsLoading.value = true
  itemsError.value = ''
  items.value = []
  fetched.value = 0
  more.value = false
  try {
    const d = await api.get(`/api/plugins/${pluginId.value}/section`,
                            { provider: provider.value, id: sec.value,
                              limit: 60, offset: 0 })
    items.value = d.items || []
    fetched.value = nextOffset(d)
    more.value = !!d.more
  } catch (e) {
    itemsError.value = e.message || String(e)
  } finally {
    itemsLoading.value = false
  }
}

async function loadMore() {
  if (loadingMore.value || itemsLoading.value) return
  loadingMore.value = true
  try {
    const d = await api.get(`/api/plugins/${pluginId.value}/section`,
                            { provider: provider.value, id: sec.value,
                              limit: 60, offset: fetched.value })
    const have = new Set(items.value.map((it) => it.ref))
    items.value = [...items.value, ...(d.items || []).filter((it) => !have.has(it.ref))]
    fetched.value = nextOffset(d)
    more.value = !!d.more
  } catch (e) {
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
  setCrumb()
  if (v) loadItems()
})

function play(it) {
  // the usual ficha, page or popup by the global movieDetail setting — the
  // hub item is just another plugin item (ref opaque, detail() fills the rest)
  if (gsettings.value.movieDetail !== 'popup')
    return router.push({ path: `/plugin-ficha/${pluginId.value}/${provider.value}`,
                         query: fichaQuery(it) })
  pdetail.value = { item: it, provider: provider.value, pluginId: pluginId.value }
}

onMounted(async () => {
  await load()
  if (sec.value) loadItems()
})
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

    <!-- level 2: the items of one apartado -->
    <template v-else>
      <div class="d-flex align-center" style="gap: 6px; margin-bottom: 10px">
        <v-btn icon="mdi-arrow-left" size="small" variant="text"
               :title="t('pluginsHub.back')" @click="backToSections" />
        <span class="text-subtitle-1">{{ secTitle }}</span>
      </div>
      <div v-if="itemsError" class="text-body-2 text-error mb-3">{{ itemsError }}</div>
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
      <div v-if="!itemsLoading && !items.length && !itemsError"
           class="text-body-2 text-medium-emphasis mt-8 text-center">
        {{ t('browse.empty') }}
      </div>
      <div v-if="more && !itemsLoading" class="text-center mt-6">
        <v-btn variant="tonal" color="primary" :loading="loadingMore" @click="loadMore">
          {{ t('browse.loadMore') }}
        </v-btn>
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
  transition: transform 0.15s, shadow 0.15s;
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
.tile-sub {
  font-size: 11.5px; line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.62);
}
</style>
