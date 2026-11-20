<script setup>
import { computed, onMounted, onUnmounted, ref, watchEffect } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarAction, toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import { refreshPlayers, defaultPlayer, playOn, players, playCtx } from '../lib/players'

const { t } = useI18n()
const route = useRoute()
const srcId = computed(() => route.params.srcId)

const src = ref(null)
const channels = ref([])
const group = ref(null) // null = todos
const loading = ref(false)
const view = ref(localStorage.getItem('va-browse-view') || 'list')
const broken = ref(new Set())
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

const groups = computed(() =>
  [...new Set(channels.value.map((c) => c.group).filter(Boolean))])
const shown = computed(() =>
  group.value ? channels.value.filter((c) => c.group === group.value) : channels.value)

const logoUrl = (c) => (c.logo_id ? `/api/darr/${srcId.value}/logo/${c.logo_id}` : '')
const subFor = (c) =>
  [c.number != null ? String(c.number) : null, c.group, c.epg_now]
    .filter(Boolean).join(' · ')

async function load() {
  loading.value = true
  try {
    channels.value = await api.get(`/api/darr/${srcId.value}/channels`)
  } catch (e) {
    channels.value = []
    toast(e.message || String(e))
  } finally {
    loading.value = false
  }
  if (!disposed) { myCrumb = src.value?.name || ''; toolbarCrumb.value = myCrumb }
}

async function play(c) {
  // la tele va al reproductor seleccionado en la barra (con su grupo, si
  // lleva); solo si nadie ha elegido todavía cae al Web
  const p = players.value.find((x) => x.id === playCtx.playerId) || defaultPlayer()
  if (!p) { toast(t('play.noPlayers')); return }
  try {
    const r = await playOn(p.id, { kind: 'darr', src_id: srcId.value, channel_id: c.id })
    toast(t('play.started', { title: r.title, player: r.player }))
  } catch (e) { toast(e.message || String(e)) }
}

function toggleView() {
  view.value = view.value === 'list' ? 'grid' : 'list'
  localStorage.setItem('va-browse-view', view.value)
}
// el toolbar es determinista: sin acción suelta, el toggle vive en el menú
toolbarAction.value = null
let myMenu = null
let myCrumb = ''
let disposed = false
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

    <div v-if="groups.length > 1" class="d-flex flex-wrap mb-3" style="gap: 8px">
      <v-chip :variant="!group ? 'flat' : 'outlined'" size="small" @click="group = null">
        {{ t('browse.allLibraries') }}
      </v-chip>
      <v-chip v-for="g in groups" :key="g" size="small"
              :variant="group === g ? 'flat' : 'outlined'" @click="group = g">
        {{ g }}
      </v-chip>
    </div>

    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <div v-if="view === 'list'" class="rows">
      <div v-for="c in shown" :key="c.id" class="row" @click="play(c)">
        <div class="row-thumb">
          <img v-if="c.logo_id && !broken.has(c.id)" :src="logoUrl(c)" loading="lazy"
               :alt="c.name" @error="broken.add(c.id)" />
          <v-icon v-else size="26" color="#6d6d6d">mdi-television-classic</v-icon>
        </div>
        <div class="row-text">
          <div class="row-title">{{ c.name }}</div>
          <div class="row-sub">{{ subFor(c) }}</div>
        </div>
      </div>
    </div>

    <div v-else class="tiles">
      <div v-for="c in shown" :key="c.id" class="tile" @click="play(c)">
        <div class="tile-img">
          <img v-if="c.logo_id && !broken.has(c.id)" :src="logoUrl(c)" loading="lazy"
               :alt="c.name" @error="broken.add(c.id)" />
          <div v-else class="tile-fallback">
            <v-icon size="44" color="#6d6d6d">mdi-television-classic</v-icon>
          </div>
        </div>
        <div class="tile-title text-truncate">{{ c.name }}</div>
        <div class="tile-sub">{{ subFor(c) }}</div>
      </div>
    </div>

    <div v-if="!loading && !shown.length"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.empty') }}
    </div>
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
.row:hover { background: rgba(255, 255, 255, 0.05); }
.row-thumb {
  width: 48px; height: 48px; flex: none;
  border-radius: 6px; overflow: hidden; background: #232323;
  display: flex; align-items: center; justify-content: center;
}
.row-thumb img { width: 100%; height: 100%; object-fit: contain; display: block; }
.row-text { min-width: 0; }
.row-title {
  font-size: 14.5px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.row-sub {
  font-size: 12.5px;
  color: #a0a0a0;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(170px, 46vw), 1fr));
  gap: 20px 16px;
}
.tile { cursor: pointer; min-width: 0; }
.tile-img {
  aspect-ratio: 16 / 9;
  border-radius: 8px;
  overflow: hidden;
  background: #232323;
  transition: transform 0.15s, box-shadow 0.15s;
}
.tile:hover .tile-img {
  transform: translateY(-2px);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.tile-img img { width: 100%; height: 100%; object-fit: contain; display: block; }
.tile-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
}
.tile-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.tile-sub { font-size: 12px; color: #a0a0a0; }
</style>
