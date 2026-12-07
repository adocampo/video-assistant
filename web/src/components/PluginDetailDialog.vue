<script setup>
// Ficha de un item de plugin: contenedor fino sobre DetailShell — la misma
// plantilla que las fichas de Plex/Dispatcharr/ficheros, sin clon de estilos.
// El detail() del proveedor ya trae la forma estándar (title/year/synopsis/
// cast 'A | B'/audio[]/subtitles[]/episodes[]…): aquí se normaliza y poco más.
// En modo página (ruta /plugin-ficha/…) puede abrirse de cero: sin item de
// rejilla, el detail() trae la ficha entera.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { fmtDuration } from '../lib/plex'
import { playPluginItem } from '../lib/players'
import DetailShell from './DetailShell.vue'
import PlayButton from './PlayButton.vue'

const props = defineProps({
  open: Boolean,
  page: Boolean,                            // modo página (ruta plugin-ficha)
  item: { type: Object, default: null },    // el item de browse/search
  refStr: { type: String, default: '' },    // ref a abrir sin item
  provider: { type: String, default: '' },
  pluginId: { type: String, default: '' },
})
const emit = defineEmits(['update:open'])
const { t } = useI18n()

const full = ref(null)        // el detail() del proveedor (si lo hay)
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
const cast = computed(() => {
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
const titleChips = computed(() => d.value.geographic_restriction
  ? [{ icon: 'mdi-map-marker-alert', color: 'warning', label: t('pluginFicha.geo') }]
  : [])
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

const refStr = computed(() => props.refStr || props.item?.ref || '')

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
    const def = (full.value.audio || []).findIndex((a) => a.default)
    if (def > 0) audio.value = String(def)
  } catch { /* ficha con lo que traía el item: sin pistas ni episodios */ }
  finally { loading.value = false }
}, { immediate: true })

async function play(player) {
  busy.value = true
  try {
    await playPluginItem(props.provider, { ...d.value },
                         { audio: audio.value, subs: subs.value, player })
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
</style>
