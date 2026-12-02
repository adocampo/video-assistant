<script setup>
// Parrilla EPG: canales × tiempo. Ventana de 6 h desplazable por horas,
// buscador «¿cuándo dan X?» y línea roja del momento actual. Los datos
// salen de la BD de VASS (endpoint /guide), no de Dispatcharr en vivo.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarCrumb } from '../lib/toolbar'
import ChannelDetailDialog from '../components/ChannelDetailDialog.vue'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const srcId = computed(() => route.params.srcId)

const HOUR_PX = 150           // ancho de una hora en pantalla
const HOURS = 6               // ventana pedida al backend
const anchor = ref(Math.floor(Date.now() / 1000 / 3600) * 3600)
const guide = ref(null)
const loading = ref(false)
const detail = ref(null)
const now = ref(Date.now())
const search = ref('')
const results = ref(null)   // null = sin búsqueda activa
const searching = ref(false)

const t0 = computed(() => anchor.value)
const pxPerSec = HOUR_PX / 3600
const winPx = computed(() => HOURS * HOUR_PX)
const hours = computed(() =>
  Array.from({ length: HOURS }, (_, i) => (t0.value + i * 3600) * 1000))
const fmtHour = (ms) => new Date(ms).toLocaleTimeString(locale.value,
  { hour: '2-digit', minute: '2-digit' })
const fmtDay = (ms) => new Date(ms).toLocaleDateString(locale.value,
  { weekday: 'short', day: 'numeric' })
const hm = (iso) => new Date(iso).toLocaleTimeString(locale.value,
  { hour: '2-digit', minute: '2-digit' })
const logoUrl = (c) => (c.logo_id ? `/api/darr/${srcId.value}/logo/${c.logo_id}` : '')

// línea del «ahora» (solo si la ventana la incluye)
const nowX = computed(() => {
  const x = (now.value / 1000 - t0.value) * pxPerSec
  return x >= 0 && x <= winPx.value ? x : null
})

function boxFor(p) {
  const s = Math.max(new Date(p.start).getTime() / 1000, t0.value)
  const e = Math.min(new Date(p.end).getTime() / 1000, t0.value + HOURS * 3600)
  return {
    left: `${(s - t0.value) * pxPerSec}px`,
    width: `${Math.max((e - s) * pxPerSec - 3, 6)}px`,
  }
}
const airingNow = (p) => {
  const n = now.value / 1000
  return new Date(p.start).getTime() / 1000 <= n && n < new Date(p.end).getTime() / 1000
}

async function load() {
  loading.value = true
  try {
    guide.value = await api.get(`/api/darr/${srcId.value}/guide`,
      { from: t0.value, hours: HOURS })
  } catch { guide.value = { channels: [] } } finally { loading.value = false }
}
const refreshing = ref(false)
async function refreshEpg() {
  refreshing.value = true
  try {
    await api.post(`/api/darr/${srcId.value}/epg/refresh`)
    await load()
  } finally { refreshing.value = false }
}
// antigüedad de lo que se está viendo (el job periódico lo refresca solo)
const updatedAgo = computed(() => {
  const ts = guide.value?.updated
  if (!ts) return ''
  const mins = Math.max(0, Math.round((now.value / 1000 - ts) / 60))
  if (mins < 1) return t('guide.updatedNow')
  if (mins < 60) return t('guide.updatedMin', { n: mins })
  return t('guide.updatedHour', { n: Math.round(mins / 60) })
})
function shift(h) { anchor.value += h * 3600 }
function goNow() { anchor.value = Math.floor(Date.now() / 1000 / 3600) * 3600 }

// --- buscador «¿cuándo dan X?» ---
let searchTimer = null
let searchSeq = 0
watch(search, (q) => {
  clearTimeout(searchTimer)
  if (!q || q.trim().length < 2) { results.value = null; return }
  searching.value = true
  searchTimer = setTimeout(async () => {
    const seq = ++searchSeq
    try {
      const r = await api.get(`/api/darr/${srcId.value}/epg/search`, { q: q.trim() })
      if (seq === searchSeq) results.value = r.results
    } catch { if (seq === searchSeq) results.value = [] }
    finally { if (seq === searchSeq) searching.value = false }
  }, 350)
})
function openProg(c, p) {
  // la ficha a pantalla completa, como las pelis y las series
  router.push(`/airing/${srcId.value}/${c.id}/${Math.floor(new Date(p.start).getTime() / 1000)}`)
}
function te(p) {
  if (p.season && p.episode) return `T${p.season} · E${p.episode}`
  return p.season ? `T${p.season}` : (p.episode ? `E${p.episode}` : '')
}
function tipFor(p) {
  return [p.title + (p.sub_title ? ` — ${p.sub_title}` : ''), te(p),
          `${hm(p.start)}–${hm(p.end)}`].filter(Boolean).join(' · ')
}
const fmtDayTime = (iso) => {
  const d = new Date(iso)
  return `${d.toLocaleDateString(locale.value, { weekday: 'short', day: 'numeric' })} · ${hm(iso)}`
}

let ticker = null, clock = null
onMounted(() => {
  load()
  ticker = setInterval(load, 300000)          // la parrilla envejece de vez en cuando
  clock = setInterval(() => { now.value = Date.now() }, 30000)
  toolbarCrumb.value = t('guide.title')
})
onUnmounted(() => {
  clearInterval(ticker); clearInterval(clock)
  if (toolbarCrumb.value === t('guide.title')) toolbarCrumb.value = ''
})
watch(anchor, load)
</script>

<template>
  <div>
    <!-- controles: hora arriba/abajo + ahora + buscador -->
    <div class="d-flex align-center mb-3" style="gap: 8px; flex-wrap: wrap">
      <v-btn icon="mdi-chevron-left" size="small" variant="tonal"
             :aria-label="t('guide.prevHour')" @click="shift(-1)" />
      <v-btn icon="mdi-chevron-right" size="small" variant="tonal"
             :aria-label="t('guide.nextHour')" @click="shift(1)" />
      <v-btn icon="mdi-chevron-double-left" size="small" variant="text"
             :aria-label="t('guide.prevDay')" @click="shift(-24)" />
      <v-btn icon="mdi-chevron-double-right" size="small" variant="text"
             :aria-label="t('guide.nextDay')" @click="shift(24)" />
      <v-btn size="small" variant="tonal" @click="goNow">{{ t('guide.now') }}</v-btn>
      <v-btn icon="mdi-refresh" size="small" variant="text" :loading="refreshing"
             :title="t('guide.refresh')" :aria-label="t('guide.refresh')"
             @click="refreshEpg" />
      <span class="text-body-2 text-medium-emphasis ms-1">
        {{ fmtDay(t0 * 1000) }} {{ fmtHour(t0 * 1000) }}
      </span>
      <span v-if="updatedAgo" class="text-caption text-medium-emphasis">
        · {{ updatedAgo }}
      </span>
      <v-spacer />
      <v-text-field v-model="search" density="compact" variant="outlined"
                    hide-details clearable :loading="searching"
                    prepend-inner-icon="mdi-magnify"
                    :placeholder="t('guide.searchHint')"
                    style="max-width: 320px" />
    </div>

    <!-- resultados del buscador -->
    <v-card v-if="results" variant="flat" class="mb-3 results" elevation="2">
      <div v-if="!results.length" class="pa-4 text-body-2 text-medium-emphasis">
        {{ t('guide.searchEmpty') }}
      </div>
      <div v-for="(p, i) in results" :key="i" class="result d-flex align-center"
           @click="openProg({ id: p.channel_id }, p)">
        <div class="res-logo">
          <img v-if="p.logo_id" :src="logoUrl(p)" loading="lazy" :alt="p.channel" />
          <v-icon v-else size="20" color="#6d6d6d">mdi-television-classic</v-icon>
        </div>
        <div class="res-when text-no-wrap">{{ fmtDayTime(p.start) }}</div>
        <div class="text-truncate" style="flex: 1 1 auto">
          <div class="text-body-2 text-truncate">
            {{ p.title }}<span v-if="p.sub_title"
                               class="text-caption text-medium-emphasis"> — {{ p.sub_title }}</span>
          </div>
          <div class="text-caption text-medium-emphasis">
            {{ [p.channel, te(p)].filter(Boolean).join(' · ') }}
          </div>
          <div v-if="p.description" class="text-caption text-medium-emphasis res-desc">
            {{ p.description }}
          </div>
        </div>
      </div>
    </v-card>

    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <!-- parrilla -->
    <div v-if="guide" class="grid-wrap" :style="{ '--hour-px': HOUR_PX + 'px' }">
      <div class="grid" :style="{ width: `calc(150px + ${winPx}px)` }">
        <!-- cabecera de horas -->
        <div class="g-head ch-col">{{ t('guide.channels') }}</div>
        <div class="g-head hours">
          <div v-for="h in hours" :key="h" class="hour-label"
               :style="{ width: HOUR_PX + 'px' }">{{ fmtHour(h) }}</div>
        </div>
        <!-- filas -->
        <template v-for="c in guide.channels" :key="c.id">
          <div class="ch-col ch-row" @click="detail = c">
            <div class="ch-logo">
              <img v-if="c.logo_id" :src="logoUrl(c)" loading="lazy" :alt="c.name" />
              <v-icon v-else size="20" color="#6d6d6d">mdi-television-classic</v-icon>
            </div>
            <div class="ch-name">
              <div class="text-body-2 text-truncate">{{ c.name }}</div>
              <div v-if="c.number" class="text-caption text-medium-emphasis">
                {{ c.number }}
              </div>
            </div>
          </div>
          <div class="lane" :style="{ width: winPx + 'px' }">
            <div v-for="(p, i) in c.programs" :key="i" class="prog"
                 :class="{ live: airingNow(p) }" :style="boxFor(p)"
                 :title="tipFor(p)" @click="openProg(c, p)">
              <span class="prog-time">{{ hm(p.start) }}{{ te(p) ? ` · ${te(p)}` : '' }}</span>
              <span class="prog-title">{{ p.title }}</span>
              <span v-if="p.sub_title" class="prog-sub">{{ p.sub_title }}</span>
            </div>
          </div>
        </template>
        <!-- línea del ahora -->
        <div v-if="nowX !== null" class="now-line"
             :style="{ left: `calc(150px + ${nowX}px)` }" />
      </div>
    </div>

    <div v-if="guide && !guide.channels.length && !loading"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('guide.empty') }}
    </div>

    <ChannelDetailDialog :open="!!detail" :src-id="srcId" :channel="detail"
                         @update:open="detail = null" />
  </div>
</template>

<style scoped>
.grid-wrap { overflow-x: auto; overflow-y: visible; }
.grid { position: relative; display: grid; grid-template-columns: 150px auto; }

.g-head {
  position: sticky; top: 0; z-index: 3;
  background: rgb(var(--v-theme-surface-glass, 32 32 32));
  background-color: rgb(var(--v-theme-surface));
  border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.09);
}
.ch-col {
  position: sticky; left: 0; z-index: 4;
  background-color: #1c1c1c;
  border-right: 1px solid rgba(var(--v-theme-on-surface), 0.09);
}
.hours { display: flex; }
.hour-label {
  flex: none;
  font-size: 12px; color: #bdbdbd;
  padding: 8px 0 8px 8px;
  border-left: 1px solid rgba(var(--v-theme-on-surface), 0.09);
}
.ch-row {
  display: flex; align-items: center; gap: 8px;
  height: 76px; padding: 0 8px; cursor: pointer;
}
.ch-row:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.ch-logo {
  width: 40px; height: 28px; flex: none;
  display: flex; align-items: center; justify-content: center;
}
.ch-logo img { max-width: 100%; max-height: 100%; object-fit: contain; }
.ch-name { min-width: 0; }

.lane {
  position: relative; height: 76px;
  border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.05);
  background-image: linear-gradient(to right,
    rgba(var(--v-theme-on-surface), 0.08) 1px, transparent 1px);
  background-size: var(--hour-px) 100%;
}
.prog {
  position: absolute; top: 4px; bottom: 4px;
  padding: 6px 10px;
  border-radius: 6px;
  background: #2c2c2c;
  overflow: hidden;
  cursor: pointer;
  display: flex; flex-direction: column; gap: 1px;
}
.prog:hover { background: #383838; }
.prog.live { background: #173e5c; }
.prog-time { font-size: 11px; color: #9e9e9e; }
.prog-title {
  font-size: 12.5px; line-height: 1.25;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.prog-sub {
  font-size: 11px; color: #8f8f8f; line-height: 1.2;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.now-line {
  position: absolute; top: 0; bottom: 0; width: 2px;
  background: #e53935; z-index: 2; pointer-events: none;
}
.results { max-width: 640px; margin-left: auto; }
.result { padding: 8px 12px; cursor: pointer; gap: 12px; }
.result:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.res-logo {
  width: 36px; height: 26px; flex: none;
  display: flex; align-items: center; justify-content: center;
}
.res-logo img { max-width: 100%; max-height: 100%; object-fit: contain; }
.res-when { font-size: 12.5px; color: #90caf9; min-width: 110px; }
.res-desc {
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden; margin-top: 2px;
}
</style>
