<script setup>
import { nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'
import { attachAutoRefresh } from '../lib/refresh'
import { watchMap, markSeen } from '../lib/watch'
import { players, playCtx, defaultPlayer, playOn } from '../lib/players'
import { gsettings } from '../lib/settings'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import FileDetailDialog from '../components/FileDetailDialog.vue'
import ProviderBadge from '../components/ProviderBadge.vue'

// Discover: the home the server composes. GET /api/discover answers the
// sections already in order — «Continue watching», what's on TV now, the
// newest library additions and TMDB trends — and this view paints exactly
// what arrives, row by row: a section that's absent (no TV source, no
// libraries, TMDB down) simply isn't here. A click never plays and never
// opens a small popup: it opens the item's full-screen card (the backend
// says which page each item has in its `detail` field), and the player is
// chosen inside that card (Play on). Only items with no card at all — live
// plugin channels — still play straight. The picker keeps the plain play
// actions: detail is an extra field the picker ignores.

const { t, locale } = useI18n()
const router = useRouter()
const sections = ref([])
const loading = ref(false)
const broken = ref(new Set())
const detail = ref(null)       // plex: { libId, ratingKey } → ItemDetailDialog
const fileDetail = ref(null)   // file: { srcId, path, name } → FileDetailDialog

const ICONS = { cont: 'mdi-play-circle-outline', tvnow: 'mdi-television-classic',
                recent: 'mdi-plus-box-outline', trending: 'mdi-fire' }

// a hard load asks the server to rebuild these rows synchronously instead of
// answering from its stale-while-revalidate cache (owner: Plex's onDeck is
// exact the moment a client stops playing, so the first paint after a move
// must show it — no second request). trending is left out on purpose: it's a
// 12 h TMDB cache that doesn't move by the minute, and making the home wait
// on TMDB on every reload is a worse home. The minute poll and the focus
// reload ride the cached path — the server's own clocks keep them honest.
const FRESH_ON_MOUNT = 'cont,nowon,recent'

async function load({ silent = false, fresh = '' } = {}) {
  if (!silent) loading.value = true
  try {
    const d = await api.get('/api/discover', { lang: locale.value, fresh })
    sections.value = Array.isArray(d?.sections) ? d.sections : []
  } catch {
    if (!silent) sections.value = []      // a background hiccup keeps the rows
  } finally {
    if (!silent) loading.value = false
  }
  // the rows only know their overflow once they're in the DOM
  nextTick(refreshAllArrows)
}
onMounted(() => load({ fresh: FRESH_ON_MOUNT }))
onMounted(() => window.addEventListener('resize', refreshAllArrows))
onUnmounted(() => window.removeEventListener('resize', refreshAllArrows))
watch(locale, load)

// the home must not go stale while it's on screen (owner: Plex progress never
// reached «Continue watching» without a hard refresh): reload when the tab
// comes back to the user and gently every minute while it's visible. Silent
// — the rows stay painted while the answer is in flight.
let detachAutoRefresh = null
onMounted(() => { detachAutoRefresh = attachAutoRefresh(() => load({ silent: true })) })
onUnmounted(() => detachAutoRefresh?.())

// the player keeps updating watchMap with its heartbeats — and it reports
// the position on pause/stop too, so this is also the «refresh the row when
// the web player stops or switches»: we debounce so we don't hammer the
// server on every beat (the sections are cached server-side, so a warm
// reload is cheap)
let deb = null
watch(watchMap, () => { clearTimeout(deb); deb = setTimeout(() => load({ silent: true }), 3000) },
      { deep: true })
onUnmounted(() => clearTimeout(deb))

function cardKey(sec, it, i) {
  return it.item_key || `${sec.id}:${i}:${it.title}`
}
function pct(it) {
  return Math.round(Math.min(1, it.progress || 0) * 100)
}
function remaining(it) {
  if (!it.duration) return ''
  const s = Math.max(0, Math.round(it.duration * (1 - (it.progress || 0))))
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60)
  return t('discover.remaining', { time: h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m` })
}
function fallbackIcon(sec) {
  if (sec.id === 'tvnow') return 'mdi-television-classic'
  if (sec.id === 'cont') return 'mdi-filmstrip'
  return 'mdi-image-outline'
}

// Corner badges: recent says where the card really lives (Plex / Local /
// Dispatcharr), nowon says who broadcasts the channel (Dispatcharr, or the
// plugin's own name). Both fields are optional extras from the server (the
// picker ignores them): recent can still be derived from the play target's
// kind when an older answer arrives without them. The badge wears the
// source's logo (source_name tells the plugin logos apart); the label rides
// as the tooltip.
const SRC_KEYS = { plex: 'srcPlex', local: 'srcLocal', dispatcharr: 'srcDispatcharr' }
function badgeFor(sec, it) {
  if (sec.id === 'recent') {
    const k = it.source
      || { plex: 'plex', file: 'local', darrvod: 'dispatcharr' }[it.action?.target?.kind]
    if (!SRC_KEYS[k]) return null
    return { provider: k, label: t(`discover.${SRC_KEYS[k]}`) }
  }
  if (sec.id === 'nowon' && it.source) {
    const label = it.source === 'dispatcharr'
      ? t('discover.srcDispatcharr')
      : (it.source_name || t('discover.srcPlugin'))
    return { provider: it.source, label, name: it.source_name || '' }
  }
  return null
}

// Netflix-style edge arrows: hovering a row reveals a chevron on each end
// (only where there's more to see) so nobody has to hunt for the thin
// scrollbar. Touch screens keep swiping and get no arrows.
const rowEls = {}                      // sec.id → the scrolling element
const canScroll = reactive({})         // sec.id → { l, r }

function registerRow(secId, el) {
  if (el) rowEls[secId] = el
  else delete rowEls[secId]
}
function updateArrows(secId) {
  const el = rowEls[secId]
  if (!el) return
  canScroll[secId] = {
    l: el.scrollLeft > 8,
    r: el.scrollLeft + el.clientWidth < el.scrollWidth - 8,
  }
}
function scrollRow(secId, dir) {
  const el = rowEls[secId]
  if (el) el.scrollBy({ left: dir * Math.max(200, el.clientWidth * 0.85),
                        behavior: 'smooth' })
}
const refreshAllArrows = () => Object.keys(rowEls).forEach(updateArrows)
function toast(msg) {
  window.dispatchEvent(new CustomEvent('vass:toast', { detail: msg }))
}

// one tap, whatever the section: always a full-screen card, never a straight
// play and never a small popup — the player is chosen inside the card
async function onAction(sec, it) {
  // trends and premieres open the full TMDB card: the search flow died on
  // the search tab, and the card shows everything TMDB knows (and says so
  // when you already have it). The item's search action stays for the picker
  if (it.tmdb_id && it.tmdb_kind) {
    router.push(`/tmdb/${it.tmdb_kind}/${it.tmdb_id}`)
    return
  }
  const a = it.action || {}
  if (a.type === 'search') {
    router.push(`/search?q=${encodeURIComponent(a.query || it.title)}`)
    return
  }
  if (a.type !== 'play') return
  // the backend says which page each item has: library items (Plex, Dispatcharr
  // VOD and files all answer the library item endpoints) open their detail
  // page, live airings open the airing card (Play on lives inside both)
  const d = it.detail || {}
  if (d.page === 'series') {
    router.push(`/series/${d.lib}/${d.key}`)
    return
  }
  if (d.page === 'airing') {
    router.push(`/airing/${d.src}/${d.channel}/${d.start}`)
    return
  }
  if (d.page === 'plugin') {
    // a plugin row (its «Continuar viendo» lent to the row): the plugin's own
    // ficha, with the resume point riding along (rs) so Play continues even
    // before the detail's own graft answers
    const q = { ref: d.ref, title: it.title }
    if (it.poster_url) q.poster = it.poster_url
    if (it.duration) q.dur = String(it.duration)
    if (it.subtitle) q.channel = it.subtitle
    if (d.rs) q.rs = String(d.rs)
    router.push({ path: `/plugin-ficha/${d.plugin}/${d.provider}`, query: q })
    return
  }
  if (d.page === 'movie') {
    // the same card the catalog uses; the global setting still decides
    // full-screen page vs popup for movies (series and airings are pages)
    if (gsettings.value.movieDetail !== 'popup')
      router.push(`/movie/${d.lib}/${d.key}`)
    else detail.value = { libId: d.lib, ratingKey: d.key }
    return
  }
  const tg = a.target || {}
  // no detail (a section built by an older server): the old detail popups
  if (tg.kind === 'plex') {
    detail.value = { libId: tg.lib_id, ratingKey: tg.rating_key }
    return
  }
  if (tg.kind === 'file') {
    fileDetail.value = { srcId: tg.src_id, path: tg.path,
                         name: tg.path.split('/').pop() }
    return
  }
  // and with no card to open at all — live plugin channels: straight to the
  // screen that's current, the same gesture the channel lists make
  try {
    const p = players.value.find((x) => x.id === playCtx.playerId) || defaultPlayer()
    if (!p) { toast(t('players.none')); return }
    const r = await playOn(p.id, { ...tg, title: it.title }, '', '',
                           { title: it.title, subtitle: it.subtitle,
                             thumb: it.poster_url || '' }, a.start || 0)
    toast(t('play.started', { title: r.title, player: r.player }))
  } catch (e) {
    toast(e?.message || t('discover.actionFailed'))
  }
}

// Mark as seen right from the card (works for Plex, VOD, files…): the backend
// propagates the seen status to Plex if the item is from Plex; we remove it
// from the row right away so it doesn't flicker until the reload agrees
async function doSeen(it) {
  try {
    await markSeen({ itemKey: it.item_key, kind: it.kind,
                     title: it.title, duration: it.duration })
    dropFromCont(it)
  } catch { toast(t('discover.actionFailed')) }
}
// Remove from the row without marking seen and without touching Plex: it comes
// back only if there's new progress (see POST /watch/hide)
async function doHide(it) {
  try {
    await api.post('/api/watch/hide', { item_key: it.item_key })
    dropFromCont(it)
  } catch { toast(t('discover.actionFailed')) }
}
function dropFromCont(it) {
  const sec = sections.value.find((s) => s.id === 'cont')
  if (sec) sec.items = sec.items.filter((x) => x.item_key !== it.item_key)
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading && !sections.length" indeterminate color="primary" />

    <section v-for="sec in sections" :key="sec.id" v-show="sec.items.length" class="disc-sec">
      <div class="section-head">
        <v-icon class="mr-2" color="primary" size="20">{{ ICONS[sec.id] || 'mdi-postage-stamp' }}</v-icon>
        <span class="text-subtitle-1">{{ t(`discover.${sec.title_key}`) }}</span>
        <!-- the streaming row answers «ver más»: the full grid of every
             showcase, right where the eye already is (the owner, 27-dic) -->
        <v-btn v-if="sec.id === 'plugins'" variant="text" size="small"
               class="ml-auto" prepend-icon="mdi-view-grid-outline"
               :to="'/discover/plugins'">
          {{ t('discover.seeAll') }}
        </v-btn>
      </div>
      <div class="cw-wrap">
        <button v-show="canScroll[sec.id]?.l" class="cw-arrow left"
                :aria-label="t('discover.scrollLeft')" @click="scrollRow(sec.id, -1)">
          <v-icon size="30">mdi-chevron-left</v-icon>
        </button>
        <div class="cw-row" :ref="el => registerRow(sec.id, el)"
             @scroll="updateArrows(sec.id)">
        <div v-for="(it, i) in sec.items" :key="cardKey(sec, it, i)"
             class="cw-card" @click="onAction(sec, it)">
          <div class="cw-poster">
            <ProviderBadge v-if="sec.id === 'cont'" :provider="it.provider || 'other'"
                           :name="it.source_name || ''" :plugin-id="it.detail?.plugin || ''"
                           :label="it.source_name || ''" />
            <ProviderBadge v-else-if="badgeFor(sec, it)" v-bind="badgeFor(sec, it)" />
            <div v-if="sec.id === 'cont'" class="cw-actions">
              <v-btn icon size="x-small" variant="tonal" color="success"
                     :title="t('play.markSeen')" @click.stop="doSeen(it)">
                <v-icon size="15">mdi-check</v-icon>
              </v-btn>
              <v-btn icon size="x-small" variant="tonal"
                     :title="t('discover.hideFromRow')" @click.stop="doHide(it)">
                <v-icon size="15">mdi-close</v-icon>
              </v-btn>
            </div>
            <img v-if="it.poster_url && !broken.has(cardKey(sec, it, i))"
                 :src="it.poster_url" loading="lazy" :alt="it.title"
                 @error="broken.add(cardKey(sec, it, i))" />
            <div v-else class="cw-fallback">
              <v-icon size="30">{{ fallbackIcon(sec) }}</v-icon>
            </div>
            <div class="cw-play">
              <v-icon size="34" color="white">mdi-play-circle-outline</v-icon>
            </div>
          </div>
          <!-- the VASS bar UNDER the poster: how much is left, at a glance -->
          <div v-if="sec.id === 'cont'" class="cw-bar"><div :style="{ width: pct(it) + '%' }" /></div>
          <div class="cw-title text-truncate">{{ it.title }}</div>
          <div class="cw-sub text-truncate">{{ it.subtitle }}</div>
          <div v-if="sec.id === 'cont'" class="cw-left">{{ remaining(it) }}</div>
        </div>
        </div>
        <button v-show="canScroll[sec.id]?.r" class="cw-arrow right"
                :aria-label="t('discover.scrollRight')" @click="scrollRow(sec.id, 1)">
          <v-icon size="30">mdi-chevron-right</v-icon>
        </button>
      </div>
    </section>

    <div v-if="!loading && !sections.length" class="cw-empty text-medium-emphasis">
      <v-icon size="46" class="mb-3">mdi-play-circle-outline</v-icon>
      <div>{{ t('discover.empty') }}</div>
    </div>

    <!-- detail dialogs: the Plex one asks resume/from-zero just like in the catalog -->
    <ItemDetailDialog :open="!!detail" :target="detail"
                      @update:open="detail = $event" />
    <FileDetailDialog :open="!!fileDetail" :file="fileDetail"
                      @update:open="fileDetail = $event" />
  </div>
</template>

<style scoped>
.disc-sec { margin-bottom: 10px; }
.section-head { display: flex; align-items: center; margin-bottom: 12px; }
.cw-wrap { position: relative; }
.cw-row {
  display: flex; gap: 16px;
  overflow-x: auto;
  padding: 4px 2px 14px;
  scrollbar-width: thin;
}
/* edge arrows: hidden until the pointer is over the row, and only on the
   side that still has cards off-screen (the JS tracks scrollLeft) */
.cw-arrow {
  position: absolute; top: 0; bottom: 0; z-index: 5;
  width: 46px; display: flex; align-items: center;
  border: 0; cursor: pointer; color: #fff; opacity: 0;
  transition: opacity .15s;
}
.cw-arrow.left {
  left: 0; justify-content: flex-start;
  background: linear-gradient(90deg, #000000b3, transparent);
  border-radius: 0 10px 10px 0;
}
.cw-arrow.right {
  right: 0; justify-content: flex-end;
  background: linear-gradient(270deg, #000000b3, transparent);
  border-radius: 10px 0 0 10px;
}
.cw-arrow .v-icon { filter: drop-shadow(0 1px 3px #000); }
.cw-wrap:hover .cw-arrow { opacity: 1; }
@media (hover: none) { .cw-arrow { display: none; } }
.cw-card { flex: 0 0 auto; width: 150px; cursor: pointer; min-width: 0; }
.cw-poster {
  position: relative;
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  transition: transform .15s, box-shadow .15s;
}
.cw-card:hover .cw-poster { transform: translateY(-2px); box-shadow: 0 6px 18px #00000080; }
.cw-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.cw-actions {
  position: absolute; top: 6px; right: 6px; z-index: 3;
  display: flex; gap: 4px; opacity: 0; transition: opacity .15s;
}
.cw-card:hover .cw-actions { opacity: 1; }
@media (hover: none) { .cw-actions { opacity: 1; } }
.cw-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.cw-play {
  position: absolute; inset: 0;
  display: flex; align-items: center; justify-content: center;
  background: #00000045; opacity: 0; transition: opacity .15s;
}
.cw-card:hover .cw-play { opacity: 1; }
.cw-bar {
  height: 4px; margin-top: 7px;
  border-radius: 2px; overflow: hidden;
  background: #ffffff26;
}
.cw-bar > div { height: 100%; background: #03a9f4; border-radius: 2px; }
.cw-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.cw-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
.cw-left { font-size: 12px; color: #8a8a8a; }
.cw-empty { margin-top: 64px; text-align: center; }
</style>
