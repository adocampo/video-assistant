<script setup>
// The global command palette (Ctrl/Cmd+K): Music Assistant's search window
// — a centered card over a dimmed, blurred page. Filter chips, «recent
// searches» and page shortcuts while empty, LIVE results while typing, and
// a footer that teaches the keys. Keyboard-only from end to end: the arrows
// walk chips, recents, pages and results (lib/palette.js is that model,
// tested without a DOM), Enter acts, Esc closes, Ctrl/Cmd+K reopens.
// Enter on a loose query (or on «view all») commits it to the classic
// /search?q= page — which stays and keeps its own grouping.
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import {
  Clapperboard, Compass, CornerDownLeft, Database, Folder, History, Puzzle,
  Search, Settings, Tv, TvMinimal, X,
} from 'lucide-vue-next'
import { api } from '../lib/api'
import { imgUrl } from '../lib/plex'
import { playPluginItem } from '../lib/players'
import { prefs, saveUserPrefs } from '../lib/prefs'
import {
  buildRows, FILTERS, moveSel, pushHistory, removeHistory, splitLocal,
} from '../lib/palette'

const props = defineProps({ open: Boolean })
const emit = defineEmits(['update:open'])
const { t, locale } = useI18n()
const router = useRouter()

const icons = {
  compass: Compass, folder: Folder, clapperboard: Clapperboard,
  'tv-minimal': TvMinimal, tv: Tv, database: Database, puzzle: Puzzle,
  settings: Settings,
}
const chipLabels = {
  all: 'palette.chipAll', movie: 'palette.chipMovies', show: 'palette.chipShows',
  tv: 'palette.chipTv', plugin: 'palette.chipPlugins',
}
const groupHeads = {
  library: 'palette.groupLibrary', tv: 'palette.groupTv',
  plugin: 'palette.groupPlugins', tmdb: 'palette.groupTmdb',
}

const q = ref('')
const filter = ref('all')
const sel = ref(-1)
const inputEl = ref(null)
const bodyEl = ref(null)

const library = ref([])
const tv = ref([])
const tmdb = ref([])
const plugins = ref([])
const loading = ref(false)

const recent = computed(() => prefs.value.searchHistory || [])
const rows = computed(() => buildRows({
  filter: filter.value, query: q.value, recent: recent.value,
  library: library.value, tv: tv.value, plugins: plugins.value, tmdb: tmdb.value,
}))
const selRow = computed(() => rows.value[sel.value] || null)
const hasResults = computed(() => rows.value.some((r) => r.type === 'result'))

// the body paints the rows with a header the first time a section appears
// (chips live in their own bar above, but they're still the first steps of
// the arrow walk)
const view = computed(() => {
  const out = []
  let last = ''
  rows.value.forEach((r, i) => {
    const cls = r.type === 'result' ? 'result-' + r.group : r.type
    const head = cls !== last && groupHeads[r.group] !== undefined
      ? groupHeads[r.group]
      : cls !== last && r.type === 'recent' ? 'palette.recent'
      : cls !== last && r.type === 'page' ? 'palette.pages'
      : ''
    last = cls
    if (r.type !== 'chip') out.push({ head, r, i })
  })
  return out
})

watch(() => props.open, (on) => {
  if (on) {
    q.value = ''
    filter.value = 'all'
    sel.value = -1
    clearResults()
    window.addEventListener('keydown', onKey)
    nextTick(() => inputEl.value?.focus())
  } else {
    window.removeEventListener('keydown', onKey)
  }
})
onUnmounted(() => window.removeEventListener('keydown', onKey))

watch(rows, () => {
  if (sel.value >= rows.value.length) sel.value = rows.value.length - 1
})
watch(sel, () => nextTick(() =>
  bodyEl.value?.querySelector(`[data-i="${sel.value}"]`)
    ?.scrollIntoView({ block: 'nearest' })))

function onKey(e) {
  if (e.key === 'ArrowDown') { e.preventDefault(); sel.value = moveSel(rows.value.length, sel.value, 1) }
  else if (e.key === 'ArrowUp') { e.preventDefault(); sel.value = moveSel(rows.value.length, sel.value, -1) }
  else if (e.key === 'Enter') { e.preventDefault(); act() }
  else if (e.key === 'Escape') { e.preventDefault(); close() }
}

function close() { emit('update:open', false) }

// --- live search ----------------------------------------------------------

let deb = null
watch(q, () => {
  clearTimeout(deb)
  sel.value = -1
  deb = setTimeout(run, 250)
})

function clearResults() {
  library.value = []; tv.value = []; tmdb.value = []; plugins.value = []
  loading.value = false
}

async function run() {
  const s = q.value.trim()
  if (!s) return clearResults()
  loading.value = true
  const stale = () => q.value.trim() !== s   // meanwhile a different query was typed
  try {
    const d = await api.get('/api/search', { q: s, lang: locale.value })
    if (stale()) return
    const sp = splitLocal(d.items)
    library.value = sp.library
    tv.value = sp.tv
    tmdb.value = d.tmdb || []
  } catch {
    if (!stale()) { library.value = []; tv.value = []; tmdb.value = [] }
  } finally {
    if (!stale()) loading.value = false
  }
  runPlugins(s)   // a slow plugin neither blocks nor hides the native rows
}

async function runPlugins(s) {
  try {
    const gs = await api.get('/api/plugins/search', { q: s, limit: 6 })
    if (q.value.trim() !== s) return
    plugins.value = (gs || []).filter((g) => (g.items || []).length)
  } catch { if (q.value.trim() === s) plugins.value = [] }
}

// --- acting on the selection -----------------------------------------------

function actAt(i) {
  sel.value = i
  act()
}

function act() {
  const r = selRow.value
  if (!r) {
    const s = q.value.trim()
    if (s) commit(s)          // Enter on a loose query: the classic results page
    return
  }
  if (r.type === 'chip') { filter.value = r.filter; return }
  if (r.type === 'recent') { q.value = r.text; return }
  if (r.type === 'page') { close(); router.push(r.to); return }
  if (r.type === 'all') {
    const s = q.value.trim()
    if (s) commit(s)
    return
  }
  actResult(r)
}

function commit(s) {
  saveUserPrefs({ searchHistory: pushHistory(prefs.value.searchHistory, s) })
  close()
  router.push({ path: '/search', query: { q: s } })
}

async function actResult(r) {
  const it = r.item
  if (r.group === 'tmdb') {
    close(); router.push(`/tmdb/${it.kind}/${it.tmdb_id}`)   // full-screen card → Seerr
    return
  }
  if (r.group === 'tv') {
    close()
    router.push(`/airing/${it.src_id}/${it.channel_id}`
                + `/${Math.floor(new Date(it.start).getTime() / 1000)}`)
    return
  }
  if (r.group === 'library') {
    close()
    // the palette is a launcher: it always lands on the full page (the
    // popup setting is for clicking cards inside a view, not for this)
    router.push(it.kind === 'show'
      ? `/series/${it.library_id}/${it.ratingKey}`
      : `/movie/${it.library_id}/${it.ratingKey}`)
    return
  }
  // plugin: a provider with a card opens the card page; without one (live)
  // it plays straight on the current player, like everywhere else
  const g = r.meta
  if (g.detail) {
    close()
    router.push({ path: `/plugin-ficha/${g.plugin_id}/${g.provider}`,
                  query: { ref: it.ref } })
    return
  }
  close()
  try {
    await playPluginItem(g.provider, it)
  } catch (e) {
    toast(t('play.sendFailed', { error: e.message || String(e) }))
  }
}

function toast(text) {
  window.dispatchEvent(new CustomEvent('vass:toast', { detail: text }))
}

async function delRecent(text) {
  await saveUserPrefs({
    searchHistory: removeHistory(prefs.value.searchHistory, text),
  })
}

// --- painting helpers --------------------------------------------------------

function sub(r) {
  const it = r.item
  if (r.group === 'tv') return [it.channel, t('search.tv')].filter(Boolean).join(' · ')
  if (r.group === 'plugin') return r.meta.title
  if (r.group === 'tmdb')
    return [it.year, t(it.kind === 'tv' ? 'nav.shows' : 'nav.movies')].filter(Boolean).join(' · ')
  const bits = [it.library_title, it.year]
  if (it.kind === 'episode' && it.grandparentTitle) bits.unshift(it.grandparentTitle)
  return bits.filter(Boolean).join(' · ')
}

function thumb(r) {
  const it = r.item
  if (r.group === 'tv')
    return it.logo_id ? `/api/darr/${it.src_id}/logo/${it.logo_id}` : ''
  if (r.group === 'plugin' || r.group === 'tmdb') return it.poster || ''
  return imgUrl(it.library_id, it.thumb)
}
</script>

<template>
  <div v-if="open" class="pal-scrim" @click.self="close">
    <div class="pal-card" role="dialog" aria-modal="true">
      <div class="pal-input">
        <Search :size="18" class="pal-search-icon" />
        <input ref="inputEl" v-model="q" :placeholder="t('palette.placeholder')"
               spellcheck="false" autocomplete="off" aria-label="search">
      </div>

      <!-- filter chips: part of the arrow walk (rows 0..4) -->
      <div class="pal-chips">
        <button v-for="(f, i) in FILTERS" :key="f" type="button"
                class="pal-chip"
                :class="{ on: filter === f, sel: sel === i }"
                @click="sel = i; filter = f">
          {{ t(chipLabels[f]) }}
        </button>
      </div>

      <div ref="bodyEl" class="pal-body">
        <template v-for="{ head, r, i } in view" :key="i">
          <div v-if="head" class="pal-head">
            <History v-if="head === 'palette.recent'" :size="13" />
            <span>{{ t(head) }}</span>
          </div>

          <!-- chips are painted above; the walk only passes through them -->
          <div v-if="r.type === 'recent'" :data-i="i" class="pal-row"
               :class="{ sel: sel === i }" @click="actAt(i)">
            <span class="pal-ico"><History :size="16" /></span>
            <span class="pal-text"><span class="pal-title">{{ r.text }}</span></span>
            <span class="pal-del" :title="t('palette.remove')"
                  @click.stop="delRecent(r.text)"><X :size="14" /></span>
          </div>

          <div v-else-if="r.type === 'page'" :data-i="i" class="pal-row"
               :class="{ sel: sel === i }" @click="actAt(i)">
            <span class="pal-ico"><component :is="icons[r.icon]" :size="16" /></span>
            <span class="pal-text"><span class="pal-title">{{ t(r.label) }}</span></span>
          </div>

          <div v-else-if="r.type === 'all'" :data-i="i" class="pal-row pal-all"
               :class="{ sel: sel === i }" @click="actAt(i)">
            <span class="pal-ico"><CornerDownLeft :size="16" /></span>
            <span class="pal-text">
              <span class="pal-title">
                {{ hasResults ? t('palette.viewAll')
                               : t('palette.searchFor', { q: q.trim() }) }}
              </span>
            </span>
          </div>

          <div v-else :data-i="i" class="pal-row" :class="{ sel: sel === i }"
               @click="actAt(i)">
            <span class="pal-thumb">
              <img v-if="thumb(r)" :src="thumb(r)" loading="lazy" :alt="r.item.title"
                   :class="{ tv: r.group === 'tv' }">
              <Tv v-else-if="r.group === 'tv'" :size="16" />
              <Clapperboard v-else :size="16" />
            </span>
            <span class="pal-text">
              <span class="pal-title">{{ r.item.title }}</span>
              <span class="pal-sub">{{ sub(r) }}</span>
            </span>
          </div>
        </template>

        <div v-if="loading" class="pal-empty">
          <v-progress-circular indeterminate :size="14" :width="2" />
          <span>{{ t('palette.searching') }}</span>
        </div>
        <div v-else-if="q.trim() && !hasResults" class="pal-empty">
          {{ t('browse.noResults') }}
        </div>
      </div>

      <div class="pal-foot">
        <span><kbd>↑↓</kbd> {{ t('palette.navigate') }}</span>
        <span><kbd>↵</kbd> {{ t('palette.open') }}</span>
        <span><kbd>esc</kbd> {{ t('palette.close') }}</span>
        <span class="pal-foot-spacer" />
        <kbd>Ctrl K</kbd>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* MA's search window: dimmed + blurred page, centered card near the top */
.pal-scrim {
  position: fixed;
  inset: 0;
  z-index: 2600;
  background: rgba(0, 0, 0, 0.5);
  backdrop-filter: blur(6px);
  -webkit-backdrop-filter: blur(6px);
  display: flex;
  justify-content: center;
  align-items: flex-start;
  padding: 10vh 16px 16px;
}
.pal-card {
  width: min(640px, 100%);
  max-width: calc(100vw - 32px);
  background: rgb(var(--v-theme-surface));
  border: 1px solid rgba(var(--v-theme-on-surface), 0.1);
  border-radius: 12px;
  box-shadow: 0 16px 48px rgba(0, 0, 0, 0.55);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.pal-input { display: flex; align-items: center; gap: 12px; padding: 14px 16px 10px; }
.pal-search-icon { color: rgba(var(--v-theme-on-surface), 0.6); flex: none; }
.pal-input input {
  flex: 1;
  min-width: 0;
  background: transparent;
  border: none;
  outline: none;
  color: rgb(var(--v-theme-on-surface));
  font-size: 16px;
  font-family: inherit;
}
.pal-chips { display: flex; gap: 6px; padding: 0 16px 10px; flex-wrap: wrap; }
.pal-chip {
  border: 1px solid rgba(var(--v-theme-on-surface), 0.16);
  background: transparent;
  color: rgba(var(--v-theme-on-surface), 0.7);
  border-radius: 999px;
  padding: 3px 12px;
  font-size: 12.5px;
  cursor: pointer;
  transition: background-color 0.12s, border-color 0.12s;
}
.pal-chip.on {
  background: rgba(3, 169, 244, 0.16);
  border-color: #03a9f4;
  color: #fff;
}
.pal-chip.sel { box-shadow: 0 0 0 2px rgba(3, 169, 244, 0.45); }
.pal-body { max-height: 46vh; overflow-y: auto; padding: 2px 8px 8px; }
.pal-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.5px;
  color: rgba(var(--v-theme-on-surface), 0.5);
  padding: 10px 8px 4px;
}
.pal-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px 8px;
  border-radius: 8px;
  cursor: pointer;
  min-width: 0;
}
.pal-row.sel { background: rgba(var(--v-theme-on-surface), 0.1); }
.pal-ico {
  width: 30px; height: 44px; flex: none;
  display: flex; align-items: center; justify-content: center;
  color: rgba(var(--v-theme-on-surface), 0.6);
}
.pal-thumb {
  width: 30px; height: 44px; flex: none;
  border-radius: 4px; overflow: hidden;
  background: rgba(var(--v-theme-on-surface), 0.06);
  display: flex; align-items: center; justify-content: center;
  color: rgba(var(--v-theme-on-surface), 0.4);
}
.pal-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.pal-thumb img.tv { object-fit: contain; padding: 3px; }
.pal-text { min-width: 0; display: flex; flex-direction: column; }
.pal-title {
  font-size: 14px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.pal-sub {
  font-size: 12px;
  color: rgba(var(--v-theme-on-surface), 0.6);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.pal-del {
  margin-left: auto;
  flex: none;
  display: flex;
  padding: 4px;
  border-radius: 6px;
  color: rgba(var(--v-theme-on-surface), 0.5);
  opacity: 0;
}
.pal-row:hover .pal-del, .pal-row.sel .pal-del { opacity: 1; }
.pal-del:hover { background: rgba(var(--v-theme-on-surface), 0.12); color: inherit; }
.pal-all .pal-title { color: #03a9f4; }
.pal-empty {
  display: flex; align-items: center; gap: 8px;
  padding: 14px 8px 8px;
  font-size: 13px;
  color: rgba(var(--v-theme-on-surface), 0.6);
}
.pal-foot {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 8px 16px;
  border-top: 1px solid rgba(var(--v-theme-on-surface), 0.1);
  font-size: 12px;
  color: rgba(var(--v-theme-on-surface), 0.6);
}
.pal-foot kbd {
  background: rgba(var(--v-theme-on-surface), 0.08);
  border-radius: 4px;
  padding: 1px 6px;
  font-family: inherit;
  font-size: 11px;
}
.pal-foot-spacer { margin-left: auto; }
</style>
