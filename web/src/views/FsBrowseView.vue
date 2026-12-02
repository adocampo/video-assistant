<script setup>
import { computed, onMounted, onUnmounted, ref, watch, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarAction, toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import { refreshPlayers } from '../lib/players'
import { fileKey, isWatched } from '../lib/watch'
import FileDetailDialog from '../components/FileDetailDialog.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()

const srcId = computed(() => route.params.srcId)
const path = computed(() => (route.params.rest || []).join('/'))

const src = ref(null)
const entries = ref([])
const parent = ref('')
const loading = ref(false)
const view = ref(localStorage.getItem('vass-browse-view') || 'list')
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

function fmtSize(b) {
  if (!b) return ''
  const mb = b / (1024 * 1024)
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${Math.round(mb)} MB`
}

async function load() {
  loading.value = true
  try {
    const d = await api.get(
      `/api/fs/${srcId.value}/ls?path=${encodeURIComponent(path.value)}`)
    entries.value = d.entries
    parent.value = d.parent
    const parts = [src.value?.name, ...path.value.split('/').filter(Boolean)]
    setCrumb(parts.filter(Boolean).join(' / '))
  } catch (e) {
    entries.value = []
    toast(e.message || String(e))
  } finally {
    loading.value = false
  }
}

function childPath(name) {
  return path.value ? `${path.value}/${name}` : name
}
// sello de visto en los vídeos del cajón (estado VASS: aquí Plex no pinta nada)
const fileSeen = (e) => !e.dir && e.video && isWatched(fileKey(srcId.value, childPath(e.name)))
const detail = ref(null) // fichero cuya ficha se muestra
async function goEntry(e) {
  if (e.dir) {
    router.push(`/browse/fs/${srcId.value}/${childPath(e.name)
      .split('/').map(encodeURIComponent).join('/')}`)
  } else if (e.video) {
    // la ficha deja elegir pantalla: antes esto disparaba contra el reproductor
    // por defecto (la pestaña) y te secuestraba la reproducción
    detail.value = { srcId: srcId.value, path: childPath(e.name), name: e.name }
  }
}
function goParent() {
  const segs = path.value.split('/').filter(Boolean).slice(0, -1)
  router.push(segs.length
    ? `/browse/fs/${srcId.value}/${segs.map(encodeURIComponent).join('/')}`
    : `/browse/fs/${srcId.value}`)
}

function toggleView() {
  view.value = view.value === 'list' ? 'grid' : 'list'
  localStorage.setItem('vass-browse-view', view.value)
}
// el toolbar es determinista: sin acción suelta, el toggle vive en el menú
toolbarAction.value = null
let myMenu = null
let myCrumb = ''
let disposed = false
function setCrumb(v) { if (!disposed) { myCrumb = v; toolbarCrumb.value = v } }
watchEffect(() => {
  myMenu = {
    items: [
      { icon: 'mdi-refresh', label: t('browse.refresh'), onClick: load },
      {
        icon: view.value === 'list' ? 'mdi-view-grid-outline' : 'mdi-view-list-outline',
        label: view.value === 'list' ? t('browse.viewGrid') : t('browse.viewList'),
        onClick: toggleView,
      },
    ],
  }
  toolbarMenu.value = myMenu
})

watch([srcId, path], load)
onMounted(async () => {
  refreshPlayers()
  const all = await api.get('/api/sources').catch(() => [])
  src.value = all.find((s) => String(s.id) === String(srcId.value)) || null
  await load()
})
onUnmounted(() => {
  disposed = true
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

    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <!-- vista lista -->
    <div v-if="view === 'list'" class="rows">
      <div v-if="path" class="row" @click="goParent">
        <div class="row-icon"><v-icon size="36" color="#e6b545">mdi-folder</v-icon></div>
        <div class="row-text">
          <div class="row-title">..</div>
          <div class="row-sub">{{ t('browse.folder') }}</div>
        </div>
      </div>
      <div v-for="e in entries" :key="e.name" class="row"
           :class="{ 'row-dim': !e.dir && !e.video }" @click="goEntry(e)">
        <div class="row-icon">
          <v-icon v-if="e.dir" size="36" color="#e6b545">mdi-folder</v-icon>
          <v-icon v-else-if="e.video" size="30" color="#42a5f5">mdi-file-video</v-icon>
          <v-icon v-else size="30" color="#6d6d6d">mdi-file-outline</v-icon>
        </div>
        <div class="row-text">
          <div class="row-title">
            {{ e.name }}
            <v-icon v-if="e.subs" size="14" color="success"
                    :title="t('detail.subsReady')">mdi-subtitles</v-icon>
            <v-icon v-if="fileSeen(e)" size="14" color="success" fill="currentColor"
                    :title="t('watch.watched')">mdi-check-circle</v-icon>
          </div>
          <div class="row-sub">
            {{ e.dir ? t('browse.folder') : fmtSize(e.size) || t('browse.file') }}
          </div>
        </div>
      </div>
    </div>

    <!-- vista miniaturas -->
    <div v-else class="tiles">
      <div v-if="path" class="tile" @click="goParent">
        <div class="tile-img tile-folder">
          <v-icon size="64" color="#e6b545">mdi-folder</v-icon>
        </div>
        <div class="tile-title">..</div>
      </div>
      <div v-for="e in entries" :key="e.name" class="tile"
           :class="{ 'row-dim': !e.dir && !e.video }" @click="goEntry(e)">
        <div class="tile-img tile-folder">
          <v-icon v-if="e.dir" size="64" color="#e6b545">mdi-folder</v-icon>
          <v-icon v-else-if="e.video" size="56" color="#42a5f5">mdi-file-video</v-icon>
          <v-icon v-else size="56" color="#6d6d6d">mdi-file-outline</v-icon>
        </div>
        <div class="tile-title text-truncate">
          {{ e.name }}
          <v-icon v-if="e.subs" size="13" color="success"
                  :title="t('detail.subsReady')">mdi-subtitles</v-icon>
          <v-icon v-if="fileSeen(e)" size="13" color="success" fill="currentColor"
                  :title="t('watch.watched')">mdi-check-circle</v-icon>
        </div>
        <div class="tile-sub">
          {{ e.dir ? t('browse.folder') : fmtSize(e.size) || t('browse.file') }}
        </div>
      </div>
    </div>

    <div v-if="!loading && !entries.length"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.empty') }}
    </div>

    <FileDetailDialog :open="!!detail" :file="detail"
                      @update:open="detail = null" />
  </div>
</template>

<style scoped>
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
.row-dim { opacity: 0.45; cursor: default; }
.row-icon {
  width: 48px; height: 48px; flex: none;
  display: flex; align-items: center; justify-content: center;
}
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
.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(170px, 46vw), 1fr));
  gap: 20px 16px;
}
.tile { cursor: pointer; min-width: 0; }
.tile-img {
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  transition: transform 0.15s, box-shadow 0.15s;
}
.tile:hover .tile-img {
  transform: translateY(-2px);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.tile-folder {
  display: flex; align-items: center; justify-content: center;
  height: 120px;
}
.tile-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.tile-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
</style>
