<script setup>
// Ficha de un item de plugin: contenedor fino sobre DetailShell — la misma
// plantilla que las fichas de Plex/Dispatcharr/ficheros, sin clon de estilos.
// El detail() del proveedor ya trae la forma estándar (title/year/synopsis/
// cast 'A | B'/audio[]/subtitles[]/episodes[]…): aquí se normaliza y poco más.
// Con IMDb en la ficha, TMDB (endpoint enrich) remata lo suyo: valoraciones,
// reparto con fotos y relacionadas. Favorito y visto se guardan aquí mismo,
// en las tablas del core, con clave plugin:{provider}:{ref}.
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'
import { fmtDuration } from '../lib/plex'
import { playPluginItem } from '../lib/players'
import { seenFor, markSeen, markUnseen, loadWatch } from '../lib/watch'
import DetailShell from './DetailShell.vue'
import PlayButton from './PlayButton.vue'
import BrandIcon from './BrandIcon.vue'
import RecGrid from './RecGrid.vue'

const props = defineProps({
  open: Boolean,
  page: Boolean,                            // modo página (ruta plugin-ficha)
  item: { type: Object, default: null },    // el item de browse/search
  refStr: { type: String, default: '' },    // ref a abrir sin item
  provider: { type: String, default: '' },
  pluginId: { type: String, default: '' },
})
const emit = defineEmits(['update:open'])
const { t, locale } = useI18n()
const router = useRouter()

const full = ref(null)        // el detail() del proveedor (si lo hay)
const enrich = ref(null)      // lo que TMDB añade por IMDb (valoraciones, fotos…)
const favorites = ref([])
const loading = ref(false)
const audio = ref('')         // índice de la pista de audio («», «0», «1»…
const subs = ref('')          // índice del subtítulo ('' = ninguno)
const busy = ref(false)
const epBusy = ref('')        // ref del episodio que está mandando a jugar
const epShown = ref(60)       // paginación de la lista de episodios

const LANGS = { es: 'Español', ca: 'Català', gl: 'Galego', eu: 'Euskera',
                en: 'Inglés', fr: 'Français', qaa: 'V.O.', qav: 'V.O.' }
const langName = (l) => LANGS[(l || '').toLowerCase()] || (l || '').toUpperCase()

const d = computed(() => ({ ...(props.item || {}), ...(full.value || {}) }))
const refStr = computed(() => props.refStr || props.item?.ref || '')
const cast = computed(() => {
  // con match TMDB, el reparto de TMDB: trae fotos para el CastRow
  if (enrich.value?.cast?.length) return enrich.value.cast.slice(0, 12)
  const c = d.value.cast
  // los plugins suelen traer el reparto como lista… o como un string suelto
  // (RTVE lo separa por « | », otros por comas: vale cualquiera)
  const list = Array.isArray(c) ? c : (typeof c === 'string' ? c.split(/[|,]/) : [])
  return list.map((x) => (typeof x === 'string' ? { name: x.trim() }
                                               : { name: (x?.name || '').trim() }))
    .filter((x) => x.name).slice(0, 12)
})
const genres = computed(() => (d.value.genres || []).filter(Boolean))
const metaLine = computed(() => [
  d.value.year,
  d.value.duration_ms ? fmtDuration(d.value.duration_ms) : '',
  d.value.program_type,
  d.value.seasons > 1 ? t('pluginFicha.seasons', { n: d.value.seasons }) : '',
].filter(Boolean).join(' · '))
const titleChips = computed(() => {
  const out = []
  if (seenNow.value)
    out.push({ icon: 'mdi-check-circle', color: 'success', label: t('watch.watched') })
  if (d.value.geographic_restriction)
    out.push({ icon: 'mdi-map-marker-alert', color: 'warning', label: t('pluginFicha.geo') })
  return out
})
const imdbUrl = computed(() => {
  const id = String(d.value.imdb || '')
  return id ? `https://www.imdb.com/title/${id.startsWith('tt') ? id : `tt${id}`}/` : ''
})
const audioItems = computed(() => (full.value?.audio || []).map((a, i) => ({
  title: a.name || langName(a.language), value: String(i),
})))
const subItems = computed(() => [
  { title: t('play.noSubs'), value: '' },
  ...(full.value?.subtitles || []).map((s, i) => ({
    title: s.name || langName(s.language), value: String(i),
  })),
])
const episodes = computed(() => (full.value?.episodes || []).map((e) => ({
  key: e.ref, poster: e.poster, title: e.title, duration_ms: e.duration_ms,
  synopsis: e.synopsis, audio_only: !!e.audio_only, busy: epBusy.value === e.ref,
  raw: e,
})))

// --- lo que TMDB remata por IMDb: valoraciones, reparto con fotos, recs ---
const imdbId = computed(() => String(full.value?.imdb || props.item?.imdb || ''))
watch(imdbId, async (id) => {
  enrich.value = null
  if (!id) return
  enrich.value = await api.get('/api/tmdb/enrich', { imdb: id, lang: locale.value })
    .catch(() => null)
    .then((r) => (r && r.tmdb_id ? r : null))
}, { immediate: true })
const ratingChips = computed(() => {
  const e = enrich.value
  if (!e?.tmdb_id) return []
  const out = []
  if (e.rating)
    out.push({ brand: 'tmdb', label: 'TMDB',
               href: `https://www.themoviedb.org/${e.kind}/${e.tmdb_id}`,
               score: Number(e.rating).toFixed(1),
               sub: e.vote_count ? t('tmdbd.votesN', { n: e.vote_count }) : '' })
  const r = e.ratings || {}
  if (r.imdb)
    out.push({ brand: 'imdb', label: 'IMDb',
               href: e.imdb_id ? `https://www.imdb.com/title/${e.imdb_id}/` : '',
               score: r.imdb.score, sub: r.imdb.votes })
  if (r.rt)
    out.push({ brand: 'rt', label: 'Rotten Tomatoes', href: r.rt.url || '',
               score: r.rt.score, sub: '' })
  return out
})
const recs = computed(() => enrich.value?.recommendations || [])

// --- favorito y visto locales (KV del core por provider+ref) ---
const itemKey = computed(() => (props.provider && refStr.value)
  ? `plugin:${props.provider}:${refStr.value}` : '')
const isFav = computed(() => favorites.value.some((x) => x.item_key === itemKey.value))
const seenNow = computed(() => seenFor(itemKey.value))
onMounted(async () => {
  loadWatch().catch(() => {})
  favorites.value = await api.get('/api/favorites').catch(() => [])
})
async function toggleFav() {
  if (!itemKey.value) return
  if (isFav.value) {
    await api.delete(`/api/favorites?item_key=${encodeURIComponent(itemKey.value)}`)
      .catch(() => {})
    favorites.value = favorites.value.filter((x) => x.item_key !== itemKey.value)
  } else {
    await api.post('/api/favorites', { item_key: itemKey.value, kind: 'movie',
      title: d.value.title || '', year: Number(d.value.year) || null,
      thumb: d.value.poster || '' }).catch(() => {})
    favorites.value = [...favorites.value, { item_key: itemKey.value, kind: 'movie' }]
  }
}
async function toggleSeen() {
  if (!itemKey.value) return
  if (seenNow.value) await markUnseen(itemKey.value)
  else await markSeen({ itemKey: itemKey.value, kind: 'movie',
                        title: d.value.title || '',
                        duration: Math.round((d.value.duration_ms || 0) / 1000) })
}

// immediate: en modo página open ya es true al montar — sin esto la ficha de
// ruta (plugin-ficha) nunca dispara la carga
watch(() => [props.open, props.item, props.refStr], async ([on]) => {
  if (!on || !refStr.value) return
  full.value = null
  audio.value = ''
  subs.value = ''
  epShown.value = 60
  if (!props.pluginId) return
  loading.value = true
  try {
    full.value = await api.get(`/api/plugins/${props.pluginId}/detail`,
      { provider: props.provider, ref: refStr.value })
    // el selector nace con algo elegido, como en Plex: la pista marcada
    // default en el detail() del proveedor (si no la hay, la primera)
    const a = full.value.audio || []
    const adef = a.findIndex((x) => x.default)
    audio.value = adef >= 0 ? String(adef) : (a.length ? '0' : '')
    const s = full.value.subtitles || []
    const sdef = s.findIndex((x) => x.default)
    subs.value = sdef >= 0 ? String(sdef) : ''
  } catch { /* ficha con lo que traía el item: sin pistas ni episodios */ }
  finally { loading.value = false }
}, { immediate: true })

async function play(player) {
  busy.value = true
  try {
    // «Sin subtítulos» elegido sobre una lista que sí tenía: apagado
    // explícito (el relay quita DEFAULT=YES de los grupos, que algunos
    // masters traen encendidos y el reproductor activa solo)
    const sub = subs.value
      || ((full.value?.subtitles || []).length ? 'none' : '')
    await playPluginItem(props.provider, { ...d.value },
                         { audio: audio.value, subs: sub, player })
    emit('update:open', false)
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally {
    busy.value = false
  }
}

async function playEpisode(row) {
  epBusy.value = row.key
  try {
    await playPluginItem(props.provider, row.raw)
    emit('update:open', false)
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally {
    epBusy.value = ''
  }
}
</script>

<template>
  <DetailShell v-if="item || full"
               :page="page" :open="open" :loading="loading"
               :hero-bg="d.backdrop || d.poster || ''" :poster="d.poster || ''"
               poster-icon="mdi-puzzle-outline"
               :title="d.title" :meta-line="metaLine" :title-chips="titleChips"
               :genres="genres" :genre-action="false" :summary="d.synopsis"
               :cast="cast" :has-actions="true" :has-media="true"
               :episodes="episodes" :ep-shown="epShown"
               @close="emit('update:open', false)"
               @back="emit('update:open', false)"
               @episode="playEpisode" @show-more="epShown += 60">
    <template #ratings>
      <div v-if="ratingChips.length" class="hero-ratings">
        <a v-for="r in ratingChips" :key="r.label" class="rating-chip"
           :href="r.href || undefined" target="_blank" rel="noopener"
           :title="r.label">
          <BrandIcon :brand="r.brand" :size="15" />
          <b>{{ r.score }}</b>
          <span v-if="r.sub" class="rating-sub">{{ r.sub }}</span>
        </a>
      </div>
    </template>
    <template #actions>
      <v-select v-if="audioItems.length" v-model="audio" :items="audioItems"
                item-title="title" item-value="value" density="compact"
                variant="outlined" hide-details class="play-select"
                :label="t('play.audioTrack')" />
      <v-select v-if="(full?.subtitles || []).length" v-model="subs"
                :items="subItems" item-title="title" item-value="value"
                density="compact" variant="outlined" hide-details class="play-select"
                :label="t('play.subTrack')" />
      <PlayButton :playing="busy" @play="play($event)" />
      <v-btn icon variant="text" :color="isFav ? 'error' : undefined"
             :title="t('series.favoritesOnly')" @click="toggleFav">
        <v-icon>{{ isFav ? 'mdi-heart' : 'mdi-heart-outline' }}</v-icon>
      </v-btn>
      <v-btn icon variant="text" :color="seenNow ? 'success' : undefined"
             :title="seenNow ? t('play.markUnseen') : t('play.markSeen')"
             @click="toggleSeen">
        <v-icon>{{ seenNow ? 'mdi-check-circle' : 'mdi-check-circle-outline' }}</v-icon>
      </v-btn>
    </template>
    <template #media>
      <div class="d-flex flex-column" style="gap: 4px; font-size: 13.5px">
        <div v-if="d.director">
          <span class="text-medium-emphasis">{{ t('pluginFicha.director') }}:</span>
          {{ d.director }}
        </div>
        <a v-if="imdbUrl" :href="imdbUrl" target="_blank" rel="noopener"
           class="text-decoration-none">
          <v-icon size="13" class="mr-1">mdi-imdb</v-icon>IMDb
        </a>
      </div>
    </template>
    <template #after>
      <div v-if="recs.length" class="page-body rec-section">
        <div class="section-head">{{ t('tmdbd.related') }}</div>
        <div class="section-sub">{{ t('series.relatedFrom') }}</div>
        <RecGrid :items="recs"
                 @open="router.push(`/tmdb/${enrich?.kind || 'movie'}/${$event.tmdb_id}`)" />
      </div>
    </template>
  </DetailShell>

  <!-- modo página sin nada que enseñar (detail falló y no había item) -->
  <div v-else-if="page" class="pa-10">
    <v-progress-linear v-if="loading" indeterminate color="primary" />
    <div v-else class="text-body-2 text-medium-emphasis text-center">
      {{ t('browse.empty') }}
    </div>
  </div>
</template>

<style scoped>
.play-select { max-width: 170px; }
.play-select :deep(.v-field) { min-height: 40px; }

/* valoraciones del héroe y relacionadas: mismo trato que en la ficha Plex */
.hero-ratings { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 12px; }
.rating-chip { display: inline-flex; align-items: center; gap: 6px;
  background: rgba(0, 0, 0, 0.45); border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 8px; padding: 4px 10px; font-size: 13px;
  color: inherit; text-decoration: none; }
a.rating-chip:hover { border-color: #03a9f4; color: #fff; }
.rating-chip b { font-size: 14px; }
.rating-sub { color: rgba(var(--v-theme-on-surface), 0.62); font-size: 11.5px; }
.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 2px; }
.section-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); margin-bottom: 10px; }
.rec-section { padding-top: 8px; }
</style>
