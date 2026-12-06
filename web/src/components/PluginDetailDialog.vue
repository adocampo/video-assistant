<script setup>
// Ficha de un item de plugin: el gesto de la ficha de peli de Plex (héroe con
// backdrop, póster, sinopsis, cast) pero alimentada por el propio item — que
// browse/search ya traen con synopsis/year/cast/… — y completada con el
// detail() del proveedor (sinopsis larga + pistas reales del master HLS).
// Al reproducir, la pista elegida viaja en audio/subs: el relay la fuerza en
// el master para que hasta los aparatos tontos arranquen en el idioma pedido.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { fmtDuration } from '../lib/plex'
import { playPluginItem } from '../lib/players'

const props = defineProps({
  open: Boolean,
  page: Boolean,                            // modo página: la misma ficha a pantalla completa
  item: { type: Object, default: null },    // el item de browse/search (en página puede no haber)
  refStr: { type: String, default: '' },    // ref a abrir sin item (la ruta /plugin-ficha/…)
  provider: { type: String, default: '' },
  pluginId: { type: String, default: '' },
})
const emit = defineEmits(['update:open'])
const { t } = useI18n()

const full = ref(null)        // el detail() del proveedor (si lo hay)
const loading = ref(false)
const audio = ref('')         // índice de la pista de audio («», «0», «1»…)
const subs = ref('')          // índice del subtítulo ('' = ninguno)
const busy = ref(false)

const LANGS = { es: 'Español', ca: 'Català', gl: 'Galego', eu: 'Euskera',
                en: 'Inglés', fr: 'Français', qaa: 'V.O.', qav: 'V.O.' }
const langName = (l) => LANGS[(l || '').toLowerCase()] || (l || '').toUpperCase()

const d = computed(() => ({ ...(props.item || {}), ...(full.value || {}) }))
const cast = computed(() => {
  const c = d.value.cast
  // los plugins suelen traer el reparto como lista… o como un string suelto
  // (RTVE lo separa por « | », otros por comas: vale cualquiera)
  const list = Array.isArray(c) ? c : (typeof c === 'string' ? c.split(/[|,]/) : [])
  return list.map((x) => (typeof x === 'string' ? x.trim() : x?.name))
    .filter(Boolean).slice(0, 9)
})
const genres = computed(() => (d.value.genres || []).filter(Boolean))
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

const refStr = computed(() => props.refStr || props.item?.ref || '')

// immediate: en modo página open ya es true al montar — sin esto la ficha de
// ruta (plugin-ficha) nunca dispara la carga y la barra queda girando eterna
watch(() => [props.open, props.item, props.refStr], async ([on]) => {
  if (!on || !refStr.value) return
  full.value = null
  audio.value = ''
  subs.value = ''
  if (!props.pluginId) return
  loading.value = true
  try {
    full.value = await api.get(`/api/plugins/${props.pluginId}/detail`,
      { provider: props.provider, ref: refStr.value })
    const def = (full.value.audio || []).findIndex((a) => a.default)
    if (def > 0) audio.value = String(def)
  } catch { /* ficha con lo que traía el item: sin pistas ni sinopsis larga */ }
  finally { loading.value = false }
}, { immediate: true })

const episodes = computed(() => full.value?.episodes || [])
// pager, no virtualización: con programas de miles de episodios (un RNE con
// 2400) montar toda la lista congelaría la pestaña; de 60 en 60 va fino
const EP_PAGE = 60
const epShown = ref(EP_PAGE)
const shownEps = computed(() => episodes.value.slice(0, epShown.value))
watch(episodes, () => { epShown.value = EP_PAGE })
const epBusy = ref('')          // ref del episodio que está mandando a jugar

async function playEpisode(ep) {
  epBusy.value = ep.ref
  try {
    await playPluginItem(props.provider, ep)
    emit('update:open', false)
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally {
    epBusy.value = ''
  }
}

async function play() {
  busy.value = true
  try {
    await playPluginItem(props.provider, { ...d.value }, { audio: audio.value, subs: subs.value })
    emit('update:open', false)
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <component :is="page ? 'div' : 'v-dialog'"
             v-bind="page ? { class: 'plugin-page' }
                           : { modelValue: open, maxWidth: 760, scrollable: true }"
             @update:model-value="emit('update:open', $event)">
    <div v-if="page && !item && !full" class="pa-10">
      <template v-if="loading">
        <v-progress-linear indeterminate color="primary" />
        <div class="text-body-2 text-medium-emphasis text-center mt-3">
          {{ t('pluginFicha.loading') }}
        </div>
      </template>
      <div v-else class="text-body-2 text-medium-emphasis text-center">
        {{ t('browse.empty') }}
      </div>
    </div>
    <v-card v-if="item || full" variant="flat" color="surface" class="ficha">
      <div class="hero">
        <div v-if="d.backdrop || d.poster" class="hero-bg"
             :style="{ backgroundImage: `url(${d.backdrop || d.poster})` }" />
        <v-btn icon variant="text" size="small" class="hero-close"
               @click="emit('update:open', false)">
          <v-icon>mdi-close</v-icon>
        </v-btn>
        <div class="hero-body">
          <v-img v-if="d.poster" :src="d.poster" cover class="hero-poster"
                 :alt="d.title">
            <template #placeholder><v-icon size="40" color="#555">mdi-puzzle-outline</v-icon></template>
          </v-img>
          <div class="hero-text">
            <div class="text-h5">{{ d.title }}</div>
            <div class="text-body-2 text-medium-emphasis mt-1">
              <span v-if="d.year">{{ d.year }}</span>
              <span v-if="d.duration_ms"> · {{ fmtDuration(d.duration_ms) }}</span>
              <span v-if="d.program_type"> · {{ d.program_type }}</span>
              <v-chip v-if="d.age" size="x-small" variant="outlined"
                      class="mx-1">{{ d.age }}</v-chip>
              <span v-if="d.seasons > 1">
                · {{ t('pluginFicha.seasons', { n: d.seasons }) }}
              </span>
              <span v-if="d.geographic_restriction" class="text-warning">
                · {{ t('pluginFicha.geo') }}
              </span>
            </div>
            <div v-if="genres.length" class="d-flex flex-wrap mt-2" style="gap: 6px">
              <v-chip v-for="g in genres" :key="g" size="x-small" variant="tonal">{{ g }}</v-chip>
            </div>
            <div class="mt-3 d-flex flex-wrap align-center" style="gap: 8px">
              <v-btn color="primary" variant="flat" prepend-icon="mdi-play"
                     :loading="busy" @click="play">
                {{ episodes.length ? t('pluginFicha.playLatest') : t('play.play') }}
              </v-btn>
              <a v-if="imdbUrl" :href="imdbUrl" target="_blank" rel="noopener"
                 class="text-caption text-medium-emphasis text-decoration-none">
                <v-icon size="13" class="mr-1">mdi-imdb</v-icon>IMDb
              </a>
            </div>
          </div>
        </div>
      </div>

      <v-card-text class="pt-4">
        <v-progress-linear v-if="loading" indeterminate color="primary" class="mb-3" />

        <p v-if="d.synopsis" class="text-body-1 mb-4">{{ d.synopsis }}</p>
        <div v-if="d.director" class="text-body-2 mb-1">
          <span class="text-medium-emphasis">{{ t('pluginFicha.director') }}:</span>
          {{ d.director }}
        </div>
        <div v-if="cast.length" class="text-body-2 mb-4">
          <span class="text-medium-emphasis">{{ t('pluginFicha.cast') }}:</span>
          {{ cast.join(', ') }}
        </div>

        <!-- pistas reales del master HLS (las publica el detail() del plugin) -->
        <div v-if="audioItems.length || (full?.subtitles || []).length"
             class="d-flex flex-wrap tracks" style="gap: 12px">
          <v-select v-if="audioItems.length" v-model="audio" :items="audioItems"
                    item-title="title" item-value="value" density="compact"
                    variant="outlined" hide-details
                    :label="t('play.audioTrack')" style="min-width: 190px" />
          <v-select v-if="(full?.subtitles || []).length" v-model="subs"
                    :items="subItems" item-title="title" item-value="value"
                    density="compact" variant="outlined" hide-details
                    :label="t('play.subTrack')" style="min-width: 190px" />
        </div>

        <!-- episodios del programa (detail() los trae del más reciente al más
             viejo): cada uno es un ref propio jugable, como en Plex -->
        <div v-if="episodes.length" class="eps">
          <div class="text-subtitle-2 mb-1">
            {{ t('pluginFicha.episodes') }}
            <span class="text-caption text-medium-emphasis">
              · {{ t('pluginFicha.episodesCount', { n: episodes.length }) }}
            </span>
          </div>
          <div v-for="ep in shownEps" :key="ep.ref" class="ep"
               @click="playEpisode(ep)">
            <v-img v-if="ep.poster" :src="ep.poster" cover class="ep-thumb" />
            <div v-else class="ep-thumb ep-noimg">
              <v-icon size="20" color="#666">mdi-play-box-outline</v-icon>
            </div>
            <div class="ep-body">
              <div class="d-flex align-center" style="gap: 8px">
                <div class="ep-title text-truncate">{{ ep.title }}</div>
                <span v-if="ep.duration_ms"
                      class="text-caption text-medium-emphasis ep-dur">
                  {{ fmtDuration(ep.duration_ms) }}</span>
              </div>
              <div v-if="ep.synopsis" class="ep-syn text-caption text-medium-emphasis">
                {{ ep.synopsis }}</div>
            </div>
            <v-icon :size="18" class="ep-play" flex-none
                    :color="epBusy === ep.ref ? 'primary' : 'medium-emphasis'"
                    :icon="epBusy === ep.ref ? 'mdi-loading mdi-spin'
                            : ep.audio_only ? 'mdi-music-box-outline'
                                            : 'mdi-play-circle-outline'" />
          </div>
          <div v-if="episodes.length > shownEps.length" class="text-center mt-2">
            <v-btn variant="text" color="primary"
                   @click="epShown += EP_PAGE">
              {{ t('pluginFicha.showMoreEps',
                   { n: Math.min(EP_PAGE, episodes.length - shownEps.length),
                     left: episodes.length - shownEps.length }) }}
            </v-btn>
          </div>
        </div>
      </v-card-text>
    </v-card>
  </component>
</template>

<style scoped>
.ficha { overflow: hidden; }
/* modo página (ajuste movieDetail ≠ popup): la misma ficha, sin marco de ventana */
.plugin-page .ficha { border-radius: 0; min-height: calc(100vh - 64px); }
.plugin-page .hero-body { max-width: 1080px; }
.hero { position: relative; }
.hero-bg {
  position: absolute; inset: 0;
  background-size: cover; background-position: center 22%;
  filter: blur(18px) brightness(0.42);
  transform: scale(1.08);
}
.hero-close { position: absolute; top: 8px; right: 8px; z-index: 2; }
.hero-body {
  position: relative; display: flex; gap: 20px; padding: 26px 24px 20px;
}
.hero-poster {
  width: 168px; flex: none; border-radius: 10px;
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
  display: flex; align-items: center; justify-content: center;
  background: rgb(var(--v-theme-surface-variant));
}
.hero-text { min-width: 0; padding-top: 6px; }
.tracks { border-top: 1px solid rgba(var(--v-theme-on-surface), 0.1); padding-top: 14px; }
.eps { border-top: 1px solid rgba(var(--v-theme-on-surface), 0.1); margin-top: 16px; padding-top: 10px; }
.ep { display: flex; gap: 12px; align-items: center; padding: 8px 4px;
      cursor: pointer; border-radius: 8px; }
.ep:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.ep-thumb { width: 96px; height: 54px; flex: none; border-radius: 6px;
            overflow: hidden; background: rgb(var(--v-theme-surface-variant));
            display: flex; align-items: center; justify-content: center; }
.ep-body { min-width: 0; flex: 1; }
.ep-title { font-size: 14px; }
.ep-dur { flex: none; }
.ep-syn { display: -webkit-box; -webkit-line-clamp: 2;
          -webkit-box-orient: vertical; overflow: hidden; }
.ep-play { flex: none; }
@media (max-width: 600px) {
  .hero-body { flex-direction: column; }
  .hero-poster { width: 120px; }
}
</style>
