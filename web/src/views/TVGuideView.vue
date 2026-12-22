<script setup>
// Library → TV: the house TV in one place. Mixes Dispatcharr channels (with
// their EPG from the DB) with the live channels plugins provide (any provider
// with media='tv' whose items carry live+epg): every channel wears ITS art
// (channel logo, program thumbnail, and only as last resort the source's
// own logo), with "now / next" by section or filter.
import { computed, onMounted, onUnmounted, ref, watch, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarMenu } from '../lib/toolbar'
import { gsettings } from '../lib/settings'
import { loadPluginSources, parseRtveDate, pluginIcon } from '../lib/plugins'
import { playPluginItem, players, playerIcon, refreshPlayers } from '../lib/players'
import { destinosDisponibles } from '../lib/destinos'
import ChannelDetailDialog from '../components/ChannelDetailDialog.vue'
import GuideProgramDetail from '../components/GuideProgramDetail.vue'
import SourceIcon from '../components/SourceIcon.vue'
import { sourceLogo } from '../lib/sources'

const { t, locale } = useI18n()

const tab = ref('canales')       // canales | guia (internal tab keys)
const srcs = ref([])          // [{key, title, kind, srcId?, provider?, channels:[…]}]
const loading = ref(false)
const active = ref(null)      // source key; null = all
const q = ref('')
// the source's own face: last-resort channel art (and its badge legend).
// A plugin's face is the icon the plugin itself ships (found by provider id);
// the core knows no plugin brand of its own.
const chLogo = (s) => {
  if (s.kind === 'plugin') {
    const url = pluginIcon(s.provider)
    return url ? { img: url, alt: s.title, square: true } : null
  }
  return sourceLogo(s.kind)
}
const broken = ref(new Set())
const detail = ref(null)      // {srcId, channel} Dispatcharr detail dialog
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

const hm = (ms) => (Number.isFinite(ms)
  ? new Date(ms).toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit' })
  : '')

// homogenized EPG: {title, start, end} in epoch ms (the rest of the fields —
// description, genres, season/episode — ride along: the program card falls
// back to them when TMDB doesn't know the program). A program without title
// or with unparseable times is no program: null, so the channel degrades to
// its old dialog instead of opening a hollow card.
function fromIso(p) {
  if (!p) return null
  const o = { ...p, start: Date.parse(p.start), end: Date.parse(p.end) }
  return o.title && Number.isFinite(o.start) && Number.isFinite(o.end) ? o : null
}
function fromRtve(p, upcoming) {
  if (!p) return null
  const o = { ...p, title: p.titulo, description: p.descripcion || p.sinopsis || '',
              start: parseRtveDate(p.inicio), end: parseRtveDate(p.fin) }
  // the plugin's own guide, when it has one: future slots on this channel
  if (Array.isArray(upcoming) && upcoming.length)
    o.upcoming = upcoming.map((u) => ({ title: u.titulo, sub_title: u.subtitulo,
                                        start: parseRtveDate(u.inicio),
                                        end: parseRtveDate(u.fin) }))
  return o.title && Number.isFinite(o.start) && Number.isFinite(o.end) ? o : null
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
  // Dispatcharr: channels + guide from the DB (same as on its Browse page)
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
      } catch { /* dead source: one less, not the whole view */ }
    }
  } catch { /* no sources */ }
  // Plugins: any live TV provider (media='tv' or live items)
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
          now: fromRtve(it.epg?.now, it.epg?.upcoming), next: fromRtve(it.epg?.next),
          item: it,
        })),
      })
    } catch { /* lazy plugin: it shows up on the next refresh */ }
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
    // Same screen-picking as Dispatcharr: tapping a plugin channel asks which
    // screen to play on, instead of going straight to the active one.
    pick.value = { src: c.src, item: c.item, name: c.name, logo: c.logo, now: c.now }
    playMsg.value = ''
  } else {
    detail.value = { srcId: c.src.srcId, channel: c.raw }
  }
}

// full-screen card for a program (Dispatcharr or plugin alike): the same
// DetailShell as movies/series, finished with /api/tv/match on the backend.
// Playing the program = playing its channel on the chosen screen.
const prog = ref(null)
function openProgram(c, p) {
  if (!p) return open(c)
  prog.value = {
    program: p,
    channel: { name: c.name, number: c.number, logo: c.logo,
               source: c.src.title, kind: c.src.kind,
               thumb: c.item?.poster || '' },
    play: c.src.kind === 'plugin'
      ? { kind: 'plugin', provider: c.src.provider, item: c.item }
      : { kind: 'darr', srcId: c.src.srcId, channelId: c.raw?.id },
  }
}
// the card opens full-screen or as a popup, like every other detail
const asPage = computed(() => gsettings.value.movieDetail !== 'popup')
// a click on the channel — row, logo or name — opens the program card when
// there's a current program; plugin channels open it always, bare-boned when
// the channel has no EPG (an event stream is still a program worth a card).
// The old dialogs (Dispatcharr detail, plugin screen-pick) are only the
// fallback for Dispatcharr channels without EPG data
function openChannel(c) {
  if (c.src.kind === 'plugin')
    openProgram(c, c.now || { title: c.name, start: NaN, end: NaN })
  else
    c.now ? openProgram(c, c.now) : open(c)
}

// light detail dialog for plugin channels: logo, what's on, and the list of
// screens (like ChannelPlayButton's menu on the Dispatcharr detail page)
const pick = ref(null)
const playMsg = ref('')
const picking = ref(false)
// the central filter (§V4.2) on the item about to play: when the guide item
// carries DRM knowledge, a Show without a ready webplayer is withheld
const destinos = computed(() => destinosDisponibles(players.value,
                                                     pick.value?.item || null))
async function playPicked(p) {
  picking.value = true
  playMsg.value = ''
  try {
    // the channel's current program travels along: the bar paints its real
    // progress on live instead of a bare 0:00
    const n = pick.value.now
    const times = n && Number.isFinite(n.start) && Number.isFinite(n.end)
      ? { programStart: Math.round(n.start / 1000),
          programEnd: Math.round(n.end / 1000) }
      : {}
    await playPluginItem(pick.value.src.provider, pick.value.item,
                         { player: p, ...times })
    pick.value = null      // playPluginItem already dispatches the toast
  } catch (e) {
    playMsg.value = e.message || String(e)
  } finally {
    picking.value = false
  }
}

// --- guide: mixed time grid --------------------------------------
// Dispatcharr sets the window from its guide (the DB); from live plugins we
// only have "now/next", which come in as two boxes per channel. The mix is
// seen here, in Library→TV, which is where the user expects it.
const HOUR_PX = 150
const HOURS = 4
const anchor = ref(Math.floor(Date.now() / 1000 / 3600) * 3600)
const now = ref(Date.now())
const guide = ref(null)
const guideLoading = ref(false)
const pxPerSec = HOUR_PX / 3600
const winPx = HOURS * HOUR_PX
const t0 = computed(() => anchor.value)
const hours = computed(() =>
  Array.from({ length: HOURS }, (_, i) => (t0.value + i * 3600) * 1000))
const fmtHour = (ms) => new Date(ms).toLocaleTimeString(locale.value,
  { hour: '2-digit', minute: '2-digit' })
const nowX = computed(() => {
  const x = (now.value / 1000 - t0.value) * pxPerSec
  return x >= 0 && x <= winPx ? x : null
})
function boxFor(p) {
  const s = Math.max(p.start / 1000, t0.value)
  const e = Math.min(p.end / 1000, t0.value + HOURS * 3600)
  return {
    left: `${(s - t0.value) * pxPerSec}px`,
    width: `${Math.max((e - s) * pxPerSec - 3, 6)}px`,
  }
}

async function loadGuide() {
  guideLoading.value = true
  const out = []
  try {
    const all = await api.get('/api/sources')
    for (const s of all.filter((x) => x.kind === 'dispatcharr')) {
      try {
        const g = await api.get(`/api/darr/${s.id}/guide`,
          { from: t0.value, hours: HOURS })
        out.push({
          key: `d-${s.id}`, title: s.name, kind: 'dispatcharr', srcId: s.id,
          channels: g.channels.map((c) => ({
            name: c.name, number: c.number,
            logo: c.logo_id ? `/api/darr/${s.id}/logo/${c.logo_id}` : '',
            raw: c,
            programs: (c.programs || [])
              .map((p) => ({ ...p, start: Date.parse(p.start), end: Date.parse(p.end) }))
              .filter((p) => Number.isFinite(p.start) && Number.isFinite(p.end)),
          })),
        })
      } catch { /* dead source: one less, not the whole guide */ }
    }
  } catch { /* no sources */ }
  for (const s of srcs.value.filter((x) => x.kind === 'plugin')) {
    out.push({
      key: s.key, title: s.title, kind: 'plugin', provider: s.provider,
      channels: s.channels.map((c) => ({
        name: c.name, number: null, logo: c.logo, item: c.item,
        programs: [c.now, c.next]
          .filter((p) => p && Number.isFinite(p.start) && Number.isFinite(p.end)),
      })),
    })
  }
  guide.value = out
  guideLoading.value = false
}
watch(tab, (v) => { if (v === 'guia' && !guide.value) loadGuide() })
function shift(h) { anchor.value += h * 3600; loadGuide() }
function goNow() {
  anchor.value = Math.floor(Date.now() / 1000 / 3600) * 3600
  loadGuide()
}

const guideRows = computed(() => {
  if (!guide.value) return []
  const needle = q.value.trim().toLowerCase()
  return guide.value
    .filter((s) => !active.value || s.key === active.value)
    .flatMap((s) => s.channels.map((c) => ({ ...c, src: s })))
    .filter((c) => !needle
      || (c.name || '').toLowerCase().includes(needle)
      || c.programs.some((p) => (p.title || '').toLowerCase().includes(needle)))
})

// clicking a channel's name in the guide opens the card of whatever is on
// air right now (the old dialogs only when the lane has nothing live)
function openGuideChan(c) {
  const n = Date.now()
  const p = (c.programs || []).find((x) => x.start <= n && n < x.end)
  p ? openProgram(c, p) : open(c)
}

// --- toolbar: manual refresh ---
let myMenu = null
watchEffect(() => {
  myMenu = {
    items: [
      { icon: 'mdi-refresh', label: t('browse.refresh'),
        onClick: () => { load(); if (guide.value) loadGuide() } },
    ],
  }
  toolbarMenu.value = myMenu
})
let timer = null
let nowTimer = null
onMounted(async () => {
  refreshPlayers()
  await load()
  timer = setInterval(load, 5 * 60000)   // the guide goes stale fast
  nowTimer = setInterval(() => { now.value = Date.now() }, 30000)
})
onUnmounted(() => {
  clearInterval(timer)
  clearInterval(nowTimer)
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

    <!-- program card: full screen (replaces the lists) or a popup over them,
         per the global movieDetail setting -->
    <GuideProgramDetail v-if="prog" :program="prog.program" :channel="prog.channel"
                        :play="prog.play" @close="prog = null" />

    <template v-if="!prog || !asPage">
    <div class="d-flex align-center flex-wrap mb-3" style="gap: 12px">
      <v-text-field v-model="q" density="compact" variant="outlined" hide-details
                    :placeholder="t('tv.search')" prepend-inner-icon="mdi-magnify"
                    clearable style="max-width: 320px" />
      <v-chip size="small" color="primary" :variant="!active ? 'flat' : 'outlined'"
              @click="active = null">
        {{ t('tv.allSources') }}
      </v-chip>
      <v-chip v-for="s in srcs" :key="s.key" size="small" color="primary"
              :variant="active === s.key ? 'flat' : 'outlined'"
              @click="active = s.key">
        <SourceIcon :source="s.kind" :name="s.title" :plugin-id="s.provider"
                    :size="14" class="mr-1" />
        {{ s.title }}
      </v-chip>
    </div>

    <v-tabs v-model="tab" density="compact" class="mb-2" slider-color="primary">
      <v-tab value="canales">{{ t('tv.tabChannels') }}</v-tab>
      <v-tab value="guia">{{ t('tv.tabGuide') }}</v-tab>
    </v-tabs>

    <template v-if="tab === 'canales'">
    <v-progress-linear v-if="loading && !srcs.length" indeterminate color="primary" />

    <template v-for="s in srcs.filter((x) => !active || x.key === active)"
              :key="s.key">
      <div v-if="!active && srcs.length > 1" class="section-head">
        <SourceIcon :source="s.kind" :name="s.title" :plugin-id="s.provider"
                    :size="15" class="mr-1" />
        <span>{{ s.title }}</span>
      </div>
      <div class="rows">
        <div v-for="(c, i) in shown.filter((x) => x.src.key === s.key)"
             :key="`${s.key}-${i}`" class="row"
             @click="openChannel(c)">
          <div class="ch-logo" @click.stop="openChannel(c)">
            <img v-if="c.logo && !broken.has(`${s.key}-${i}`)" :src="c.logo"
                 loading="lazy" :alt="c.name" @error="broken.add(`${s.key}-${i}`)" />
            <!-- no channel logo and no program thumbnail: the source's own
                 face, as last resort (owner: every channel wears ITS art) -->
            <img v-else-if="chLogo(s)" :src="chLogo(s).img" :alt="s.title"
                 :title="s.title" class="ch-src" />
            <v-icon v-else size="24" color="#6d6d6d">mdi-television-classic</v-icon>
            <!-- the badge only where nothing else names the source: with a
                 source filter active, or grouped under a section head in
                 «all sources», it just repeats what the view already says
                 (owner: every card wearing its source's badge is redundant) -->
            <span v-if="!active && srcs.length === 1" class="ch-badge" :class="s.kind">
              <img v-if="chLogo(s)" :src="chLogo(s).img" :alt="s.title"
                   :title="s.title" class="ch-badge-logo"
                   :class="{ square: chLogo(s).square }" />
              <template v-else>{{ s.title }}</template>
            </span>
          </div>
          <div class="ch-main">
            <div class="ch-name" @click.stop="openChannel(c)">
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
    </template>

    <!-- mixed guide: channels × time, all sources on the same grid -->
    <template v-else>
      <div class="d-flex align-center mb-1" style="gap: 4px">
        <v-btn size="x-small" variant="text" icon="mdi-chevron-left"
               :title="t('tv.guidePrev')" @click="shift(-HOURS)" />
        <v-btn size="x-small" variant="tonal" @click="goNow">{{ t('tv.guideNow') }}</v-btn>
        <v-btn size="x-small" variant="text" icon="mdi-chevron-right"
               :title="t('tv.guideNext')" @click="shift(HOURS)" />
        <v-progress-linear v-if="guideLoading" indeterminate color="primary"
                           class="ms-3" style="max-width: 160px" />
      </div>
      <div class="guide-scroll">
        <div class="guide">
          <div class="g-corner"></div>
          <div class="g-hours" :style="{ width: winPx + 'px' }">
            <div v-for="h in hours" :key="h" class="g-hour"
                 :style="{ width: HOUR_PX + 'px' }">{{ fmtHour(h) }}</div>
          </div>
          <template v-for="(c, i) in guideRows" :key="`${c.src.key}-${i}`">
            <div class="g-chan" @click="openGuideChan(c)">
              <img v-if="c.logo && !broken.has(`g-${i}`)" :src="c.logo"
                   loading="lazy" :alt="c.name" @error="broken.add(`g-${i}`)" />
              <img v-else-if="chLogo(c.src)" :src="chLogo(c.src).img"
                   :alt="c.src.title" :title="c.src.title" class="g-chan-src" />
              <span class="g-chan-name">
                <span v-if="c.number != null" class="ch-num">{{ c.number }}</span>
                {{ c.name }}
              </span>
            </div>
            <div class="g-lane" :style="{ width: winPx + 'px' }">
              <div v-for="(p, j) in c.programs" :key="j" class="g-box"
                   :class="c.src.kind" :style="boxFor(p)" @click="openProgram(c, p)">
                <span class="g-box-title">{{ p.title }}</span>
                <span class="g-box-time">{{ fmtHour(p.start) }}</span>
              </div>
              <div v-if="nowX != null" class="g-now" :style="{ left: nowX + 'px' }" />
            </div>
          </template>
        </div>
      </div>
      <div v-if="guide && !guideRows.length && !guideLoading"
           class="text-body-2 text-medium-emphasis mt-8 text-center">
        {{ t('browse.noResults') }}
      </div>
    </template>
    </template>

    <ChannelDetailDialog :open="!!detail" :src-id="detail?.srcId"
                         :channel="detail?.channel"
                         @update:open="detail = null" />

    <!-- plugin channel: pick a screen before playing (like Dispatcharr) -->
    <v-dialog :model-value="!!pick" max-width="380" @update:model-value="pick = null">
      <v-card v-if="pick" rounded="lg">
        <div class="d-flex align-center px-4 pt-4" style="gap: 12px">
          <div class="ch-logo">
            <img v-if="pick.logo" :src="pick.logo" :alt="pick.name" />
            <v-icon v-else size="24" color="#6d6d6d">mdi-television-classic</v-icon>
          </div>
          <div style="min-width: 0">
            <div class="text-subtitle-1 text-truncate">{{ pick.name }}</div>
            <div v-if="pick.now" class="text-caption text-medium-emphasis text-truncate">
              {{ pick.now.title }} · {{ hm(pick.now.start) }}–{{ hm(pick.now.end) }}
            </div>
          </div>
        </div>
        <v-list density="compact" class="pt-2 pb-1">
          <div class="text-caption text-medium-emphasis px-4 pb-1">
            {{ t('play.playOn') }}
          </div>
          <v-list-item v-for="d in destinos" :key="d.p.id"
                       :prepend-icon="playerIcon(d.p)" :disabled="picking || !d.ok"
                       :title="d.ok ? '' : t(`players.webplayer.reasons.${d.code}`)"
                       @click="d.ok && playPicked(d.p)">
            <v-list-item-title>{{ d.p.name }}</v-list-item-title>
            <v-list-item-subtitle>{{ d.ok ? d.p.profile
              : t(`players.webplayer.reasons.${d.code}`) }}</v-list-item-subtitle>
          </v-list-item>
          <div v-if="!players.length" class="text-body-2 text-medium-emphasis px-4 py-2">
            {{ t('play.noPlayers') }}
          </div>
        </v-list>
        <div v-if="playMsg" class="text-body-2 play-msg px-4 pb-3">{{ playMsg }}</div>
      </v-card>
    </v-dialog>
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
/* last-resort art inside the box: the source's own logo, centered */
.ch-logo img.ch-src { width: 62%; height: 62%; border-radius: 6px; }
.ch-badge {
  position: absolute; left: 0; bottom: 0; right: 0;
  font-size: 8.5px; font-weight: 700; letter-spacing: 0.04em;
  text-align: center; padding: 1px 2px; line-height: 1.3;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  background: #00897bdd; color: #fff;
}
.ch-badge.plugin { background: #7e57c2dd; }
/* the brand logo rides white on the badge: readable on any badge color —
   except the square app-icon art, which keeps its own colors */
.ch-badge-logo { height: 9px; filter: brightness(0) invert(1); }
.ch-badge-logo.square { height: 11px; border-radius: 2px; filter: none; }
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
.play-msg { color: #8fd19e; }
.ch-next {
  font-size: 11.5px; color: rgba(var(--v-theme-on-surface), 0.55);
}
/* guide grid: fixed channel column + lanes with horizontal scroll */
.guide-scroll { overflow-x: auto; }
.guide { display: grid; grid-template-columns: 150px auto; }
.g-corner {
  position: sticky; left: 0; z-index: 3;
  background: rgb(var(--v-theme-background));
}
.g-hours { display: flex; border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.12); }
.g-hour {
  flex: none; font-size: 11px; padding: 4px 0 4px 6px;
  color: rgba(var(--v-theme-on-surface), 0.6);
  border-left: 1px solid rgba(var(--v-theme-on-surface), 0.08);
}
.g-chan {
  position: sticky; left: 0; z-index: 2;
  display: flex; align-items: center; gap: 8px;
  height: 56px; padding: 0 8px;
  background: rgb(var(--v-theme-background));
  border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.06);
  cursor: pointer; overflow: hidden;
}
.g-chan img {
  width: 44px; height: 30px; flex: none; object-fit: contain;
  background: rgb(var(--v-theme-surface)); border-radius: 4px;
}
.g-chan img.g-chan-src {
  width: 30px; height: 30px; border-radius: 6px; background: none;
}
.g-chan-name {
  font-size: 12px; line-height: 1.25;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}
.g-lane {
  position: relative; height: 56px;
  border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.06);
}
.g-box {
  position: absolute; top: 4px; bottom: 4px;
  display: flex; flex-direction: column; justify-content: center;
  gap: 2px; padding: 4px 8px; overflow: hidden;
  border-radius: 6px; cursor: pointer;
  background: rgba(var(--v-theme-surface), 0.9);
  border: 1px solid rgba(var(--v-theme-on-surface), 0.1);
}
.g-box:hover { border-color: rgb(var(--v-theme-primary)); }
.g-box.plugin { border-left: 3px solid #7e57c2; }
.g-box.dispatcharr { border-left: 3px solid #00897b; }
.g-box-title {
  font-size: 11.5px; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis;
}
.g-box-time { font-size: 10px; color: rgba(var(--v-theme-on-surface), 0.55); }
.g-now {
  position: absolute; top: 0; bottom: 0; width: 2px;
  background: #e53935; pointer-events: none;
}
</style>
