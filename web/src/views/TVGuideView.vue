<script setup>
// Librería → TV: la tele de la casa en un sitio. Mezcla los canales de
// Dispatcharr (con su EPG de la BD) con los canales en directo que aporten
// los plugins (cualquier proveedor con media='tv' cuyos items traigan live+epg):
// logos con chapa de la fuente y «ahora / después» por secciones o filtro.
import { computed, onMounted, onUnmounted, ref, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarMenu } from '../lib/toolbar'
import { loadPluginSources, parseRtveDate } from '../lib/plugins'
import { playPluginItem } from '../lib/players'
import ChannelDetailDialog from '../components/ChannelDetailDialog.vue'

const { t, locale } = useI18n()

const srcs = ref([])          // [{key, title, kind, srcId?, provider?, channels:[…]}]
const loading = ref(false)
const active = ref(null)      // key de fuente; null = todas
const q = ref('')
const broken = ref(new Set())
const detail = ref(null)      // {srcId, channel} ficha Dispatcharr
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

const hm = (ms) => (Number.isFinite(ms)
  ? new Date(ms).toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit' })
  : '')

// EPG homogeneizado: {title, start, end} en epoch ms
function fromIso(p) {
  if (!p) return null
  return { title: p.title, start: Date.parse(p.start), end: Date.parse(p.end) }
}
function fromRtve(p) {
  if (!p) return null
  return { title: p.titulo, start: parseRtveDate(p.inicio), end: parseRtveDate(p.fin) }
}
function pctOf(now) {
  if (!now || !Number.isFinite(now.start) || !Number.isFinite(now.end) || now.end <= now.start)
    return null
  const p = ((Date.now() - now.start) / (now.end - now.start)) * 100
  return Math.min(100, Math.max(0, p))
}

async function load() {
  loading.value = true
  const out = []
  // Dispatcharr: canales + guía de la BD (igual que en su página de Browse)
  try {
    const all = await api.get('/api/sources')
    for (const s of all.filter((x) => x.kind === 'dispatcharr')) {
      try {
        const [chans, epg] = await Promise.all([
          api.get(`/api/darr/${s.id}/channels`),
          api.get(`/api/darr/${s.id}/epg`).catch(() => ({ channels: {} })),
        ])
        const guide = epg.channels || {}
        out.push({
          key: `d-${s.id}`, title: s.name, kind: 'dispatcharr', srcId: s.id,
          channels: chans.map((c) => ({
            name: c.name, number: c.number,
            logo: c.logo_id ? `/api/darr/${s.id}/logo/${c.logo_id}` : '',
            now: fromIso(guide[c.id]?.now), next: fromIso(guide[c.id]?.next),
            raw: c,
          })),
        })
      } catch { /* fuente caída: una menos, no la vista entera */ }
    }
  } catch { /* sin fuentes */ }
  // Plugins: cualquier proveedor de TV en directo (media='tv' o items live)
  for (const p of await loadPluginSources()) {
    if (p.media && p.media !== 'tv') continue
    try {
      const d = await api.get(`/api/plugins/browse/${encodeURIComponent(p.id)}?limit=100`)
      const chans = (d.items || []).filter((it) => it.live)
      if (!chans.length) continue
      out.push({
        key: `p-${p.id}`, title: p.title, kind: 'plugin', provider: p.id,
        channels: chans.map((it) => ({
          name: it.channel || it.title,
          logo: it.poster || '',
          now: fromRtve(it.epg?.now), next: fromRtve(it.epg?.next),
          item: it,
        })),
      })
    } catch { /* plugin perezoso: sale en el siguiente refresco */ }
  }
  srcs.value = out
  loading.value = false
}

const shown = computed(() => {
  const needle = q.value.trim().toLowerCase()
  const pool = srcs.value.filter((s) => !active.value || s.key === active.value)
  return pool.flatMap((s) => s.channels.map((c) => ({ ...c, src: s })))
    .filter((c) => !needle
      || (c.name || '').toLowerCase().includes(needle)
      || (c.now?.title || '').toLowerCase().includes(needle))
})

function open(c) {
  if (c.src.kind === 'plugin') {
    playPluginItem(c.src.provider, c.item).catch((e) =>
      toast(e.message || String(e)))
  } else {
    detail.value = { srcId: c.src.srcId, channel: c.raw }
  }
}

// --- toolbar: refresco a mano ---
let myMenu = null
watchEffect(() => {
  myMenu = {
    items: [
      { icon: 'mdi-refresh', label: t('browse.refresh'), onClick: load },
    ],
  }
  toolbarMenu.value = myMenu
})
let timer = null
onMounted(async () => {
  await load()
  timer = setInterval(load, 5 * 60000)   // la guía envejece rápido
})
onUnmounted(() => {
  clearInterval(timer)
  if (toolbarMenu.value === myMenu) toolbarMenu.value = null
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

    <div class="d-flex align-center flex-wrap mb-3" style="gap: 12px">
      <v-text-field v-model="q" density="compact" variant="outlined" hide-details
                    :placeholder="t('tv.search')" prepend-inner-icon="mdi-magnify"
                    clearable style="max-width: 320px" />
      <v-chip size="small" :variant="!active ? 'flat' : 'outlined'"
              @click="active = null">
        {{ t('tv.allSources') }}
      </v-chip>
      <v-chip v-for="s in srcs" :key="s.key" size="small"
              :variant="active === s.key ? 'flat' : 'outlined'"
              @click="active = s.key">
        {{ s.title }}
      </v-chip>
    </div>

    <v-progress-linear v-if="loading && !srcs.length" indeterminate color="primary" />

    <template v-for="s in srcs.filter((x) => !active || x.key === active)"
              :key="s.key">
      <div v-if="!active && srcs.length > 1" class="section-head">
        <v-icon size="15" class="mr-1"
                :color="s.kind === 'plugin' ? 'primary' : 'teal'">
          {{ s.kind === 'plugin' ? 'mdi-puzzle-outline' : 'mdi-television-classic' }}
        </v-icon>
        <span>{{ s.title }}</span>
      </div>
      <div class="rows">
        <div v-for="(c, i) in shown.filter((x) => x.src.key === s.key)"
             :key="`${s.key}-${i}`" class="row" @click="open(c)">
          <div class="ch-logo">
            <img v-if="c.logo && !broken.has(`${s.key}-${i}`)" :src="c.logo"
                 loading="lazy" :alt="c.name" @error="broken.add(`${s.key}-${i}`)" />
            <v-icon v-else size="24" color="#6d6d6d">mdi-television-classic</v-icon>
            <span class="ch-badge" :class="s.kind">{{ s.title }}</span>
          </div>
          <div class="ch-main">
            <div class="ch-name">
              <span v-if="c.number != null" class="ch-num">{{ c.number }}</span>
              {{ c.name }}
            </div>
            <template v-if="c.now">
              <div class="ch-now text-truncate">
                {{ c.now.title }}
                <span class="ch-time">{{ hm(c.now.start) }}–{{ hm(c.now.end) }}</span>
              </div>
              <div v-if="pctOf(c.now) != null" class="ch-prog">
                <div :style="{ width: pctOf(c.now) + '%' }" />
              </div>
              <div v-if="c.next" class="ch-next text-truncate">
                {{ t('tv.then') }}: {{ c.next.title }} · {{ hm(c.next.start) }}
              </div>
            </template>
            <div v-else class="ch-next">{{ t('tv.noEpg') }}</div>
          </div>
          <v-icon size="18" color="rgba(var(--v-theme-on-surface), 0.4)">
            mdi-play-circle-outline
          </v-icon>
        </div>
      </div>
    </template>

    <div v-if="!loading && !shown.length"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ srcs.length ? t('browse.noResults') : t('tv.empty') }}
    </div>

    <ChannelDetailDialog :open="!!detail" :src-id="detail?.srcId"
                         :channel="detail?.channel"
                         @update:open="detail = null" />
  </div>
</template>

<style scoped>
.section-head { display: flex; align-items: center; margin: 14px 0 6px; }
.rows { display: flex; flex-direction: column; }
.row {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 8px;
  border-radius: 10px;
  cursor: pointer;
  min-width: 0;
}
.row:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.ch-logo {
  position: relative;
  width: 84px; height: 52px; flex: none;
  border-radius: 8px; overflow: hidden;
  background: rgb(var(--v-theme-surface));
  border: 1px solid rgba(var(--v-theme-on-surface), 0.08);
  display: flex; align-items: center; justify-content: center;
}
.ch-logo img { width: 100%; height: 100%; object-fit: contain; display: block; }
.ch-badge {
  position: absolute; left: 0; bottom: 0; right: 0;
  font-size: 8.5px; font-weight: 700; letter-spacing: 0.04em;
  text-align: center; padding: 1px 2px; line-height: 1.3;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  background: #00897bdd; color: #fff;
}
.ch-badge.plugin { background: #7e57c2dd; }
.ch-main { flex: 1; min-width: 0; }
.ch-name { font-size: 14px; font-weight: 500; }
.ch-num {
  font-size: 11px; color: rgba(var(--v-theme-on-surface), 0.5);
  margin-right: 6px;
}
.ch-now { font-size: 13px; }
.ch-time {
  font-size: 11.5px; color: rgba(var(--v-theme-on-surface), 0.55);
  margin-left: 6px;
}
.ch-prog {
  height: 3px; border-radius: 2px; margin: 4px 0 2px;
  background: rgba(var(--v-theme-on-surface), 0.12);
}
.ch-prog > div { height: 100%; border-radius: 2px; background: rgb(var(--v-theme-primary)); }
.ch-next {
  font-size: 11.5px; color: rgba(var(--v-theme-on-surface), 0.55);
}
</style>
