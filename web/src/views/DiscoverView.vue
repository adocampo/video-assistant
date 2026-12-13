<script setup>
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl } from '../lib/plex'
import { watchMap, markSeen } from '../lib/watch'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import FileDetailDialog from '../components/FileDetailDialog.vue'
import ProviderBadge from '../components/ProviderBadge.vue'

// Discover: "Continue watching", everything left half-finished regardless of
// its origin (Plex movies and shows, loose files, and whatever else comes:
// YouTube, Dispatcharr…). Poster with the progress bar underneath so you can
// see at a glance how much of each is left. A click opens the usual detail
// page, which asks whether to continue where you left off or start over.

const { t, locale } = useI18n()
const items = ref([])
const loading = ref(false)
const broken = ref(new Set())
const detail = ref(null)       // plex: { libId, ratingKey } → ItemDetailDialog
const fileDetail = ref(null)   // file: { srcId, path, name } → FileDetailDialog

async function load() {
  loading.value = true
  try {
    const d = await api.get('/api/watch/resume', { lang: locale.value })
    items.value = Array.isArray(d?.items) ? d.items : []
  } catch {
    items.value = []
  } finally {
    loading.value = false
  }
}
onMounted(load)

// the player keeps updating watchMap with its heartbeats: we refresh the row
// with a debounce so we don't hammer the server on every beat
let deb = null
watch(watchMap, () => { clearTimeout(deb); deb = setTimeout(load, 3000) }, { deep: true })
onUnmounted(() => clearTimeout(deb))

function pct(it) {
  if (!it.duration) return 0
  return Math.min(100, Math.round((it.position / it.duration) * 100))
}
function remaining(it) {
  if (!it.duration) return ''
  const s = Math.max(0, it.duration - it.position)
  const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60)
  return t('discover.remaining', { time: h ? `${h}h ${String(m).padStart(2, '0')}m` : `${m}m` })
}
function subLine(it) {
  if (it.show && it.season != null && it.ep != null)
    return `${it.show} · ${t('discover.epLabel', { s: it.season, e: it.ep })}`
  if (it.show) return it.show
  return it.year || ''
}
function poster(it) {
  if (!it.thumb || broken.value.has(it.item_key)) return ''
  // plex: relative path through our proxy (the token isn't visible to the browser);
  // files: absolute TMDB URL, as is
  return it.source === 'plex' ? imgUrl(it.lib_id, it.thumb) : it.thumb
}
function fallbackIcon(it) {
  if (it.kind === 'episode') return 'mdi-television-classic'
  if (it.source === 'other') return 'mdi-play-box-multiple-outline'
  return 'mdi-filmstrip'
}
function onCard(it) {
  if (it.source === 'plex')
    detail.value = { libId: it.lib_id, ratingKey: it.rating_key }
  else if (it.source === 'file')
    fileDetail.value = { srcId: it.src_id, path: it.path,
                         name: it.path.split('/').pop() }
  else
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: t('discover.notResumable') }))
}
function toast(msg) {
  window.dispatchEvent(new CustomEvent('vass:toast', { detail: msg }))
}
// Mark as seen right from the card (works for Plex, VOD, files…): the backend
// propagates the seen status to Plex if the item is from Plex, and the row is
// refreshed by the watchMap debounce; we remove it right away so it doesn't flicker
async function doSeen(it) {
  try {
    await markSeen({ itemKey: it.item_key, kind: it.kind,
                     title: it.title, duration: it.duration })
    items.value = items.value.filter((x) => x.item_key !== it.item_key)
  } catch { toast(t('discover.actionFailed')) }
}
// Remove from the row without marking seen and without touching Plex: it comes
// back only if there's new progress (see POST /watch/hide)
async function doHide(it) {
  try {
    await api.post('/api/watch/hide', { item_key: it.item_key })
    items.value = items.value.filter((x) => x.item_key !== it.item_key)
  } catch { toast(t('discover.actionFailed')) }
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading && !items.length" indeterminate color="primary" />

    <section v-else-if="items.length">
      <div class="section-head">
        <v-icon class="mr-2" color="primary" size="20">mdi-play-circle-outline</v-icon>
        <span class="text-subtitle-1">{{ t('discover.continueWatching') }}</span>
      </div>
      <div class="cw-row">
        <div v-for="it in items" :key="it.item_key" class="cw-card" @click="onCard(it)">
          <div class="cw-poster">
            <ProviderBadge :provider="it.provider || 'other'" />
            <div class="cw-actions">
              <v-btn icon size="x-small" variant="tonal" color="success"
                     :title="t('play.markSeen')" @click.stop="doSeen(it)">
                <v-icon size="15">mdi-check</v-icon>
              </v-btn>
              <v-btn icon size="x-small" variant="tonal"
                     :title="t('discover.hideFromRow')" @click.stop="doHide(it)">
                <v-icon size="15">mdi-close</v-icon>
              </v-btn>
            </div>
            <img v-if="poster(it)" :src="poster(it)" loading="lazy" :alt="it.title"
                 @error="broken.add(it.item_key)" />
            <div v-else class="cw-fallback">
              <v-icon size="30">{{ fallbackIcon(it) }}</v-icon>
            </div>
            <div class="cw-play">
              <v-icon size="34" color="white">mdi-play-circle-outline</v-icon>
            </div>
          </div>
          <!-- the VASS bar UNDER the poster: how much is left, at a glance -->
          <div class="cw-bar"><div :style="{ width: pct(it) + '%' }" /></div>
          <div class="cw-title text-truncate">{{ it.title }}</div>
          <div class="cw-sub text-truncate">{{ subLine(it) }}</div>
          <div class="cw-left">{{ remaining(it) }}</div>
        </div>
      </div>
    </section>

    <div v-else-if="!loading" class="cw-empty text-medium-emphasis">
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
.section-head { display: flex; align-items: center; margin-bottom: 12px; }
.cw-row {
  display: flex; gap: 16px;
  overflow-x: auto;
  padding: 4px 2px 14px;
  scrollbar-width: thin;
}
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
