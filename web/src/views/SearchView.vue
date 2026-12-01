<script setup>
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import { gsettings } from '../lib/settings'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'

const { t, locale } = useI18n()
const router = useRouter()
const q = ref('')
const items = ref([])
const searched = ref(false)
const loading = ref(false)
const detail = ref(null)
const broken = ref(new Set())
const k = (r) => r.kind === 'airing'
  ? `a-${r.src_id}-${r.channel_id}-${r.start}`
  : `${r.library_id}-${r.ratingKey}`

let deb = null
watch(q, () => {
  clearTimeout(deb)
  deb = setTimeout(run, 400)
})

async function run() {
  const s = q.value.trim()
  if (!s) {
    items.value = []
    searched.value = false
    return
  }
  loading.value = true
  try {
    const d = await api.get(`/api/search?q=${encodeURIComponent(s)}`)
    items.value = d.items
  } catch {
    items.value = []
  } finally {
    loading.value = false
    searched.value = true
  }
}

function fmtWhen(iso) {
  return new Date(iso).toLocaleString(locale.value,
    { weekday: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
function subFor(r) {
  if (r.kind === 'airing')
    return [r.channel || t('search.tv'), fmtWhen(r.start)].join(' • ')
  const bits = [r.library_title, r.year, fmtDuration(r.duration)]
  if (r.kind === 'episode') bits.splice(1, 0, r.grandparentTitle)
  return bits.filter(Boolean).join(' • ')
}
function open(r) {
  // la ficha que toque: serie a página (como en /series), peli y emisión
  // según el ajuste global movieDetail (pantalla completa o ventana), y
  // emisión IPTV con su ficha a pantalla completa (canal + TMDB si lo hay)
  if (r.kind === 'airing')
    return router.push(`/airing/${r.src_id}/${r.channel_id}`
                       + `/${Math.floor(new Date(r.start).getTime() / 1000)}`)
  if (r.kind === 'show') return router.push(`/series/${r.library_id}/${r.ratingKey}`)
  if (gsettings.value.movieDetail !== 'popup')
    return router.push(`/movie/${r.library_id}/${r.ratingKey}`)
  detail.value = { libId: r.library_id, ratingKey: r.ratingKey }
}
</script>

<template>
  <div>
    <v-text-field v-model="q" :placeholder="t('search.placeholder')"
                  variant="outlined" density="compact" hide-details
                  prepend-inner-icon="mdi-magnify" clearable autofocus
                  style="max-width: 420px" />

    <v-progress-linear v-if="loading" indeterminate color="primary" class="mt-2" />

    <div v-if="items.length" class="rows mt-2">
      <div v-for="r in items" :key="k(r)" class="row" @click="open(r)">
        <div class="row-thumb">
          <img v-if="r.kind === 'airing' && r.logo_id && !broken.has(k(r))"
               class="tv" :src="`/api/darr/${r.src_id}/logo/${r.logo_id}`"
               loading="lazy" :alt="r.channel" @error="broken.add(k(r))" />
          <v-icon v-else-if="r.kind === 'airing'" size="26"
                  color="#6d6d6d">mdi-television-classic</v-icon>
          <img v-else-if="r.thumb && !broken.has(k(r))" :src="imgUrl(r.library_id, r.thumb)"
               loading="lazy" :alt="r.title" @error="broken.add(k(r))" />
        </div>
        <div class="row-text">
          <div class="row-title">{{ r.title }}</div>
          <div class="row-sub">{{ subFor(r) }}</div>
        </div>
      </div>
    </div>

    <div v-else-if="searched && !loading"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.noResults') }}
    </div>
    <div v-else-if="!searched"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('search.hint') }}
    </div>

    <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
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
}
.row-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.row-thumb img.tv { object-fit: contain; padding: 4px; }
.row-thumb .v-icon { width: 100%; height: 100%; display: flex;
  align-items: center; justify-content: center; }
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
</style>
