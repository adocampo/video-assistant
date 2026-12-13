<script setup>
import { computed, onMounted, onUnmounted, ref, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarAction, toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import ChannelDetailDialog from '../components/ChannelDetailDialog.vue'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const srcId = computed(() => route.params.srcId)

const src = ref(null)
const channels = ref([])
const epg = ref({}) // channel_id → { now, next } (Dispatcharr guide)
const detail = ref(null) // channel whose detail dialog is shown
const group = ref(null) // null = all
const loading = ref(false)
const view = ref(localStorage.getItem('vass-browse-view') || 'grid')
const broken = ref(new Set())
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

const groups = computed(() =>
  [...new Set(channels.value.map((c) => c.group).filter(Boolean))])
const shown = computed(() =>
  group.value ? channels.value.filter((c) => c.group === group.value) : channels.value)

const logoUrl = (c) => (c.logo_id ? `/api/darr/${srcId.value}/logo/${c.logo_id}` : '')
const hm = (iso) => (iso ? new Date(iso).toLocaleTimeString(locale.value,
  { hour: '2-digit', minute: '2-digit' }) : '')
function subFor(c) {
  const e = epg.value[c.id]?.now
  const bits = [c.number != null ? String(c.number) : null]
  if (e) bits.push(`${e.title} · ${hm(e.start)}–${hm(e.end)}`)
  else bits.push(c.group)
  return bits.filter(Boolean).join(' · ')
}
// for the grid: current program separately (title + times + progress),
// shown small under the logo
function progFor(c) {
  const e = epg.value[c.id]?.now
  if (!e) return { text: c.group || '', pct: null }
  const s = new Date(e.start).getTime() / 1000
  const en = new Date(e.end).getTime() / 1000
  const pct = en > s ? Math.min(100, Math.max(0,
    ((Date.now() / 1000 - s) / (en - s)) * 100)) : null
  return { text: `${e.title} · ${hm(e.start)}–${hm(e.end)}`, pct }
}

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
  loadEpg()
  if (!disposed) { myCrumb = src.value?.name || ''; toolbarCrumb.value = myCrumb }
}

// the guide doesn't block the list: it arrives when it can and refreshes every minute
let epgTimer = null
async function loadEpg() {
  try {
    const r = await api.get(`/api/darr/${srcId.value}/epg`)
    if (!disposed) epg.value = r.channels || {}
  } catch { /* you can live fine without a guide: the list shows the group instead */ }
}

// a click opens the detail page (logo + now + schedule); playback is decided there
function openFicha(c) { detail.value = c }

function toggleView() {
  view.value = view.value === 'list' ? 'grid' : 'list'
  localStorage.setItem('vass-browse-view', view.value)
}
// the toolbar is deterministic: no loose action, the toggle lives in the menu
// shortcut to the guide: button in the toolbar (in the three-dots menu it went unnoticed)
let myGuideAction = null
watchEffect(() => {
  myGuideAction = { icon: 'mdi-calendar-clock', title: t('guide.title'),
    onClick: () => router.push(`/browse/darr/${srcId.value}/guide`) }
  toolbarAction.value = myGuideAction
})
// the toolbar is deterministic: no loose action, the toggle lives in the menu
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
  const all = await api.get('/api/sources').catch(() => [])
  src.value = all.find((s) => String(s.id) === String(srcId.value)) || null
  await load()
  epgTimer = setInterval(loadEpg, 60000)
})
onUnmounted(() => {
  disposed = true
  clearInterval(epgTimer)
  if (toolbarAction.value === myGuideAction) toolbarAction.value = null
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
      <v-chip color="primary" :variant="!group ? 'flat' : 'outlined'" size="small" @click="group = null">
        {{ t('browse.allLibraries') }}
      </v-chip>
      <v-chip v-for="g in groups" :key="g" size="small" color="primary"
              :variant="group === g ? 'flat' : 'outlined'" @click="group = g">
        {{ g }}
      </v-chip>
    </div>

    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <div v-if="view === 'list'" class="rows">
      <div v-for="c in shown" :key="c.id" class="row" @click="openFicha(c)">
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
      <div v-for="c in shown" :key="c.id" class="tile" @click="openFicha(c)">
        <div class="tile-img">
          <img v-if="c.logo_id && !broken.has(c.id)" :src="logoUrl(c)" loading="lazy"
               :alt="c.name" @error="broken.add(c.id)" />
          <div v-else class="tile-fallback">
            <v-icon size="44" color="#6d6d6d">mdi-television-classic</v-icon>
          </div>
          <div v-if="progFor(c).pct != null" class="tile-prog">
            <div class="tile-prog-fill" :style="{ width: progFor(c).pct + '%' }" />
          </div>
        </div>
        <div class="tile-title text-truncate">
          <span v-if="c.number != null" class="tile-num">{{ c.number }}</span>
          {{ c.name }}
        </div>
        <div class="tile-sub text-truncate">{{ progFor(c).text }}</div>
      </div>
    </div>

    <div v-if="!loading && !shown.length"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.empty') }}
    </div>

    <ChannelDetailDialog :open="!!detail" :src-id="srcId" :channel="detail"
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
.row-thumb {
  width: 48px; height: 48px; flex: none;
  border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface));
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
  color: rgba(var(--v-theme-on-surface), 0.62);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(210px, 46vw), 1fr));
  gap: 22px 16px;
}
.tile { cursor: pointer; min-width: 0; }
.tile-img {
  position: relative;
  aspect-ratio: 16 / 9;
  border-radius: 10px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  border: 1px solid rgba(var(--v-theme-on-surface), 0.08);
  transition: transform 0.15s, box-shadow 0.15s;
}
.tile:hover .tile-img {
  transform: translateY(-2px);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
/* logos get some breathing room: centered content with padding around */
.tile-img img {
  width: 100%; height: 100%; object-fit: contain; display: block;
  padding: 14px 18px;
}
.tile-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
}
/* progress of the current program, glued to the card's bottom edge */
.tile-prog {
  position: absolute; left: 0; right: 0; bottom: 0;
  height: 3px; background: rgba(var(--v-theme-on-surface), 0.12);
}
.tile-prog-fill { height: 100%; background: rgb(var(--v-theme-primary)); }
.tile-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.tile-num {
  font-size: 11px; color: rgba(var(--v-theme-on-surface), 0.5);
  margin-right: 4px;
}
.tile-sub {
  font-size: 11.5px; line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.62);
}
</style>
