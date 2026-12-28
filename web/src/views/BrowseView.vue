<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import { toolbarAction, toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import SourceIcon from '../components/SourceIcon.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()

// levels: root (sources) → library (content) → show (seasons) → episodes
const libId = computed(() => (route.params.libId ? Number(route.params.libId) : null))
const key = computed(() => route.params.key || null)
const key2 = computed(() => route.params.key2 || null)
const level = computed(() =>
  key2.value ? 'episodes' : key.value ? 'show' : libId.value ? 'library' : 'root')

const libsCache = ref([])
const lib = ref(null)
const rows = ref([])
const total = ref(0)
const loading = ref(false)
const detail = ref(null)
const broken = ref(new Set())
const sentinel = ref(null)
const showTitle = ref('')
const seasonTitle = ref('')
const PAGE = 60
let start = 0

const SORTS = { added: 'addedAt:desc', title: 'title:asc', year: 'year:desc' }
const SRC_ICONS = {
  plex: { icon: 'mdi-plex', color: '#e5a00d' },
  harddisk: { icon: 'mdi-harddisk', color: '#42a5f5' },
  nas: { icon: 'mdi-nas', color: '#66bb6a' },
  samba: { icon: 'mdi-folder-network', color: '#ab47bc' },
  tv: { icon: 'mdi-television-classic', color: '#ff7043' },
  puzzle: { icon: 'mdi-puzzle-outline', color: '#7e57c2' },
}
const sort = ref(localStorage.getItem('vass-browse-sort') || 'added')
const view = ref(localStorage.getItem('vass-browse-view') || 'list')
const paged = computed(() => level.value === 'library')
const hasMore = computed(() => paged.value && rows.value.length < total.value)
const parentPath = computed(() => {
  const i = route.path.lastIndexOf('/')
  return i > 0 ? route.path.slice(0, i) : '/browse'
})
const k = (r) => `${r.library_id}-${r.ratingKey}`

function subFor(r) {
  if (r.kind === 'movie') {
    return [r.year, ...(r.genre || []).slice(0, 2)].filter(Boolean).join(' • ')
  }
  if (r.kind === 'episode') {
    return [`T${r.parentIndex} · E${r.index}`, fmtDuration(r.duration)]
      .filter(Boolean).join(' • ')
  }
  return [r.year].filter(Boolean).join(' • ')
}

async function loadCrumbTitles() {
  showTitle.value = ''
  seasonTitle.value = ''
  if (level.value === 'show') {
    showTitle.value = (await api.get(`/api/libraries/${libId.value}/item/${key.value}`)).title
  } else if (level.value === 'episodes') {
    showTitle.value = (await api.get(`/api/libraries/${libId.value}/item/${key.value}`)).title
    seasonTitle.value = (await api.get(`/api/libraries/${libId.value}/item/${key2.value}`)).title
  }
}

async function load(reset = true) {
  loading.value = true
  try {
    if (reset) { start = 0; rows.value = [] }
    if (level.value === 'root') {
      const browsable = await api.get('/api/browse')
      rows.value = browsable.map((r) => {
        const ic = SRC_ICONS[r.icon] || SRC_ICONS.harddisk
        return {
          folder: true, title: r.title, icon: ic.icon, color: ic.color,
          // branded sources wear their logo in the list (SourceIcon decides);
          // a plugin row carries its plugin id so the icon comes from the plugin
          sourceKind: ['dispatcharr', 'plugin'].includes(r.kind) ? r.kind : '',
          sourceName: r.title,
          sourcePluginId: r.plugin_id || r.id,
          providerId: r.id,
          sub: r.kind === 'library'
            ? `${r.sub} · ${r.lib_kind === 'movie' ? t('nav.movies') : t('nav.shows')}`
            : r.sub,
          to: r.kind === 'library' ? `/browse/${r.id}`
            : r.kind === 'dispatcharr' ? `/browse/darr/${r.id}`
              : r.kind === 'plugin' ? `/browse/plugin/${r.id}`
                : `/browse/fs/${r.id}`,
        }
      })
      // a plugin row announces its media count once VA holds one: the biggest
      // of its declared apartados is the catalogue that row has in hand
      // (Netflix's Destacados, Movistar's Catálogo). Asked quietly and patched
      // when it answers — Browse never waits on a plugin, and a plugin without
      // counts simply shows none.
      for (const row of rows.value) {
        if (row.sourceKind !== 'plugin' || !row.sourcePluginId) continue
        api.get(`/api/plugins/${row.sourcePluginId}/sections`,
                { provider: row.providerId })
          .then((d) => {
            const n = Math.max(0, ...(d.sections || []).map((s) => s.count || 0))
            if (n) row.sub = [row.sub, t('browse.countTitles', { n })]
              .filter(Boolean).join(' · ')
          })
          .catch(() => { /* a plugin that won't answer has no count to show */ })
      }
      total.value = rows.value.length
      setCrumb('')
    } else {
      lib.value = libsCache.value.find((l) => l.id === libId.value) || null
      if (level.value === 'library') {
        const d = await api.get(
          `/api/libraries/${libId.value}/items?start=${start}&size=${PAGE}`
          + `&sort=${SORTS[sort.value]}`)
        for (const it of d.items) it.library_id = libId.value
        rows.value.push(...d.items)
        total.value = d.total
      } else if (level.value === 'show') {
        const kids = await api.get(`/api/libraries/${libId.value}/children/${key.value}`)
        rows.value = kids.map((s) => ({
          folder: true, title: s.title, icon: 'mdi-folder', sub: t('browse.folder'),
          to: `/browse/${libId.value}/${key.value}/${s.ratingKey}`,
        }))
        total.value = kids.length
      } else {
        const kids = await api.get(`/api/libraries/${libId.value}/children/${key2.value}`)
        for (const it of kids) it.library_id = libId.value
        rows.value = kids
        total.value = kids.length
      }
      await loadCrumbTitles()
      setCrumb([lib.value?.title, showTitle.value, seasonTitle.value]
        .filter(Boolean).join(' / '))
    }
  } catch {
    rows.value = []
  } finally {
    loading.value = false
  }
}

async function loadMore() {
  if (loading.value || !hasMore.value) return
  start += PAGE
  await load(false)
}

function setSort(s) {
  sort.value = s
  localStorage.setItem('vass-browse-sort', s)
  load(true)
}
function toggleView() {
  view.value = view.value === 'list' ? 'grid' : 'list'
  localStorage.setItem('vass-browse-view', view.value)
}

// toolbar three-dots menu (like MA's)
// the toolbar is deterministic: Browse doesn't use a loose action (the toggle lives in the menu)
toolbarAction.value = null
let myMenu = null
let myCrumb = ''
let disposed = false
function setCrumb(v) { if (!disposed) { myCrumb = v; toolbarCrumb.value = v } }
watchEffect(() => {
  const items = [{ icon: 'mdi-refresh', label: t('browse.refresh'), onClick: () => load(true) }]
  if (level.value === 'library') {
    items.push(
      { icon: 'mdi-plus-box-multiple-outline', label: t('browse.sortAdded'),
        checked: sort.value === 'added', onClick: () => setSort('added') },
      { icon: 'mdi-sort-alphabetical-ascending', label: t('browse.sortTitle'),
        checked: sort.value === 'title', onClick: () => setSort('title') },
      { icon: 'mdi-calendar-range', label: t('browse.sortYear'),
        checked: sort.value === 'year', onClick: () => setSort('year') },
    )
  }
  items.push({
    icon: view.value === 'list' ? 'mdi-view-grid-outline' : 'mdi-view-list-outline',
    label: view.value === 'list' ? t('browse.viewGrid') : t('browse.viewList'),
    onClick: toggleView,
  })
  myMenu = { items }
  toolbarMenu.value = myMenu
})

function openRow(r) {
  if (r.folder) return router.push(r.to)
  if (r.kind === 'show') return router.push(`/browse/${r.library_id}/${r.ratingKey}`)
  detail.value = { libId: r.library_id, ratingKey: r.ratingKey }
}

watch([libId, key, key2], () => load(true))

let io = null
onMounted(async () => {
  libsCache.value = await api.get('/api/libraries').catch(() => [])
  await load(true)
  await nextTick()
  io = new IntersectionObserver((e) => { if (e[0].isIntersecting) loadMore() })
  if (sentinel.value) io.observe(sentinel.value)
})
onUnmounted(() => {
  io?.disconnect()
  disposed = true
  if (toolbarMenu.value === myMenu) toolbarMenu.value = null
  if (toolbarCrumb.value === myCrumb) toolbarCrumb.value = ''
})
</script>

<template>
  <div>
    <v-progress-linear v-if="loading && !rows.length" indeterminate color="primary" />

    <!-- ============ list view ============ -->
    <div v-if="view === 'list'" class="rows">
      <div v-if="level !== 'root'" class="row" @click="router.push(parentPath)">
        <div class="row-icon"><v-icon size="36" color="#e6b545">mdi-folder</v-icon></div>
        <div class="row-text">
          <div class="row-title">..</div>
          <div class="row-sub">{{ t('browse.folder') }}</div>
        </div>
      </div>
      <template v-for="(r, i) in rows" :key="r.ratingKey || r.title || i">
        <div v-if="r.folder" class="row" @click="openRow(r)">
          <div class="row-icon">
            <SourceIcon v-if="r.sourceKind" :source="r.sourceKind"
                        :name="r.sourceName" :plugin-id="r.sourcePluginId" :size="30" />
            <v-icon v-else size="36" :color="r.color || '#e6b545'">{{ r.icon }}</v-icon>
          </div>
          <div class="row-text">
            <div class="row-title">{{ r.title }}</div>
            <div class="row-sub">{{ r.sub }}</div>
          </div>
        </div>
        <div v-else class="row" @click="openRow(r)">
          <div class="row-thumb">
            <img v-if="r.thumb && !broken.has(k(r))" :src="imgUrl(r.library_id, r.thumb)"
                 loading="lazy" :alt="r.title" @error="broken.add(k(r))" />
          </div>
          <div class="row-text">
            <div class="row-title">{{ r.title }}</div>
            <div class="row-sub">{{ subFor(r) }}</div>
          </div>
        </div>
      </template>
    </div>

    <!-- ============ thumbnail view ============ -->
    <div v-else class="tiles">
      <div v-if="level !== 'root'" class="tile" @click="router.push(parentPath)">
        <div class="tile-img tile-folder"><v-icon size="64" color="#e6b545">mdi-folder</v-icon></div>
        <div class="tile-title">..</div>
        <div class="tile-sub">{{ t('browse.folder') }}</div>
      </div>
      <template v-for="(r, i) in rows" :key="r.ratingKey || r.title || i">
        <div v-if="r.folder" class="tile" @click="openRow(r)">
          <div class="tile-img tile-folder">
            <SourceIcon v-if="r.sourceKind" :source="r.sourceKind"
                        :name="r.sourceName" :plugin-id="r.sourcePluginId" :size="40" />
            <v-icon v-else size="64" :color="r.color || '#e6b545'">{{ r.icon }}</v-icon>
          </div>
          <div class="tile-title text-truncate">{{ r.title }}</div>
          <div class="tile-sub">{{ r.sub }}</div>
        </div>
        <div v-else class="tile" @click="openRow(r)">
          <div class="tile-img">
            <img v-if="r.thumb && !broken.has(k(r))" :src="imgUrl(r.library_id, r.thumb)"
                 loading="lazy" :alt="r.title" @error="broken.add(k(r))" />
          </div>
          <div class="tile-title text-truncate">{{ r.title }}</div>
          <div class="tile-sub">{{ subFor(r) }}</div>
        </div>
      </template>
    </div>

    <div v-if="!loading && !rows.length" class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.empty') }}
      <router-link v-if="level === 'root'" to="/settings/sources" class="text-primary ms-1">
        {{ t('browse.goSources') }}
      </router-link>
    </div>

    <div ref="sentinel" class="sentinel">
      <v-progress-linear v-if="loading && rows.length" indeterminate color="primary" />
    </div>

    <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
  </div>
</template>

<style scoped>
/* --- list view (MA-style rows: 48px thumb + title + sub) --- */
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
.row-icon {
  width: 48px; height: 48px; flex: none;
  display: flex; align-items: center; justify-content: center;
}
.row-thumb {
  width: 48px; height: 48px; flex: none;
  border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface));
}
.row-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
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

/* --- thumbnail view --- */
.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(170px, 46vw), 1fr));
  gap: 20px 16px;
}
.tile { cursor: pointer; min-width: 0; }
.tile-img {
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  transition: transform 0.15s, box-shadow 0.15s;
}
.tile:hover .tile-img {
  transform: translateY(-2px);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.tile-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.tile-folder {
  display: flex; align-items: center; justify-content: center;
  aspect-ratio: auto; height: 120px;
}
.tile-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.tile-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
.sentinel { height: 24px; margin-top: 12px; }
</style>
