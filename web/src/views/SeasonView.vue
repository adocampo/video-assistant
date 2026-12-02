<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import { toolbarCrumb, crumbs } from '../lib/toolbar'
import { plexKey, fileKey, watchOf, seenFor, progressPct, resumeAt, bulkWatch, markSeen, markUnseen } from '../lib/watch'
import { gsettings } from '../lib/settings'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import ProviderBadge from '../components/ProviderBadge.vue'
import BrandIcon from '../components/BrandIcon.vue'
import { libProviders } from '../lib/providers'

// La ficha de álbum de MA, versión Temporada: cabecera con póster y sinopsis
// de TMDB, y los episodios con su still, duración, fecha y sinopsis. Botón
// para ver todos los episodios de la serie de golpe (agrupados por
// temporada). El clic en un episodio abre la ficha del capítulo (calidad,
// pistas de audio/subtítulos, reproducción).

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()

// lo que esta vista fijó en el toolbar: solo limpio lo que sigue siendo mío,
// y nada de escribir después de desmontadas (los fetch pueden llegar tarde)
let disposed = false
let myCrumb = ''
let myCrumbs = []

// visionado: manda el estado de VASS; si no lo tenemos, el contador de Plex.
// En librerías de ficheros la clave es file:{src}:{path}, como en la ficha.
function epKey(e) {
  return e._fs ? fileKey(e._fs.src, e._fs.path) : plexKey(libId.value, e.ratingKey)
}
function epSeen(e) { return seenFor(epKey(e), e._fs ? false : e.viewCount) }
function epPct(e) {
  const w = watchOf(epKey(e))
  return w && !w.completed ? progressPct(epKey(e)) : 0
}

const libId = computed(() => Number(route.params.libId))
const showKey = computed(() => String(route.params.showKey))
const seasonKey = computed(() => String(route.params.seasonKey))
// chapa de origen de la ficha (mapa compartido de la SPA)
const prov = computed(() => libProviders().value[libId.value] || 'other')

const show = ref(null)
const seasons = ref([])
const season = ref(null)
const episodes = ref([])
const tmdbSeason = ref(null)
const leaves = ref([])          // todos los episodios (modo «todos»)
const allMode = ref(false)
const detail = ref(null)
const loading = ref(true)
const playBusy = ref(false)
const broken = ref(new Set())

const tmdbId = computed(() => {
  const g = (show.value?.guids || []).find((x) => x.startsWith('tmdb://'))
  return g ? Number(g.slice(7)) : null
})
const seasonNum = computed(() => season.value?.index ?? 1)

// Tomatometer y Palomimeter de esta temporada (RT, cacheado en el servidor)
const rtS = ref({})
function goBack() {
  if (window.history.state?.back) router.back()
  else router.push(`/series/${libId.value}/${showKey.value}`)
}

// episodios TMDB indexados por número: still + sinopsis + fecha buena
const epMap = computed(() =>
  Object.fromEntries((tmdbSeason.value?.episodes || []).map((e) => [e.episode, e])))

const poster = computed(() => {
  if (season.value?.thumb && !broken.value.has('poster'))
    return imgUrl(libId.value, season.value.thumb)
  return tmdbSeason.value?.poster || ''
})

const metaLine = computed(() => {
  const bits = []
  const y = (season.value?.year || tmdbSeason.value?.air_date || '').toString().slice(0, 4)
  if (y) bits.push(y)
  const n = season.value?.leafCount || episodes.value.length
  if (n) bits.push(t('series.episodesN', { n }))
  return bits.join(' · ')
})

// en modo «todos», los episodios agrupados por temporada
const groups = computed(() => {
  if (!allMode.value) {
    return [{ n: seasonNum.value, title: season.value?.title,
              episodes: episodes.value, useTmdb: true }]
  }
  const bySeason = new Map()
  for (const e of leaves.value) {
    const k = e.parentIndex ?? 1
    if (!bySeason.has(k)) bySeason.set(k, [])
    bySeason.get(k).push(e)
  }
  return [...bySeason.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([n, eps]) => ({
      n, useTmdb: false,
      title: seasons.value.find((s) => s.index === n)?.title
        || t('series.seasonN', { n }),
      episodes: eps,
    }))
})

// miniatura del capítulo: still de TMDB → thumb de Plex → icono. Si una
// fuente falla al cargar se marca y probamos con la siguiente.
function stillOf(e, useTmdb) {
  const ts = useTmdb ? epMap.value[e.index] : null
  if (ts?.still && !broken.value.has(`t${e.ratingKey}`))
    return { url: ts.still, tag: 't' }
  if (e.thumb && !broken.value.has(`p${e.ratingKey}`))
    return { url: imgUrl(libId.value, e.thumb), tag: 'p' }
  return null
}
function airFor(e, useTmdb) {
  if (useTmdb) {
    const ts = epMap.value[e.index]
    if (ts?.air_date) return ts.air_date
  }
  return e.originallyAvailableAt || ''
}
function summaryFor(e, useTmdb) {
  if (useTmdb) return epMap.value[e.index]?.overview || e.summary || ''
  return e.summary || ''
}
async function load() {
  loading.value = true
  allMode.value = false
  leaves.value = []
  tmdbSeason.value = null
  try {
    const [item, kids, eps] = await Promise.all([
      api.get(`/api/libraries/${libId.value}/item/${showKey.value}`, { lang: locale.value }),
      api.get(`/api/libraries/${libId.value}/children/${showKey.value}`, { lang: locale.value }),
      api.get(`/api/libraries/${libId.value}/children/${seasonKey.value}`, { lang: locale.value }),
    ])
    show.value = item
    seasons.value = kids
    season.value = kids.find((s) => String(s.ratingKey) === seasonKey.value)
      || await api.get(`/api/libraries/${libId.value}/item/${seasonKey.value}`,
                       { lang: locale.value })
    episodes.value = eps
    if (disposed) return
    toolbarCrumb.value = `${item.title} · ${season.value?.title || ''}`
    myCrumb = toolbarCrumb.value
    myCrumbs = [
      { title: t('nav.shows'), to: '/series' },
      { title: item.title || '', to: `/series/${libId.value}/${showKey.value}` },
      { title: season.value?.title || '' },
    ]
    crumbs.value = myCrumbs
    const g = (item.guids || []).find((x) => x.startsWith('tmdb://'))
    if (g) {
      tmdbSeason.value = await api.get(
        `/api/tmdb/tv/${Number(g.slice(7))}/season/${season.value?.index ?? 1}`,
        { lang: locale.value }).catch(() => null)
      rtS.value = {}
      api.get(`/api/tmdb/ratings/tv/${Number(g.slice(7))}/season/${season.value?.index ?? 1}`)
        .then((r) => { rtS.value = r || {} }).catch(() => {})
    }
  } catch {
    season.value = null
  } finally {
    loading.value = false
  }
}
onMounted(load)
watch(() => [route.params.libId, route.params.showKey, route.params.seasonKey], load)
onUnmounted(() => {
  disposed = true
  if (toolbarCrumb.value === myCrumb) toolbarCrumb.value = ''
  if (crumbs.value === myCrumbs) crumbs.value = []
})

async function toggleAll() {
  allMode.value = !allMode.value
  if (allMode.value && !leaves.value.length) {
    try {
      leaves.value = await api.get(`/api/libraries/${libId.value}/leaves/${showKey.value}`)
    } catch { leaves.value = [] }
  }
}

// «Reproducir» de la temporada: al primer episodio sin ver (según VASS), si no
// al que esté a medias, y si no al último; abre su ficha (página o popup)
async function playSeason() {
  playBusy.value = true
  try {
    const pool = episodes.value
    const ep = pool.find((e) => !epSeen(e))
      || pool.find((e) => resumeAt(epKey(e)) > 0)
      || pool[pool.length - 1]
    if (ep) openEp(ep)
  } catch { /* qué hacer */ } finally {
    playBusy.value = false
  }
}

function openEp(e) {
  // con el ajuste en «pantalla completa» el capítulo abre como vista propia
  // (misma ficha que las pelis); en «ventana emergente», el popup de siempre
  if (gsettings.value.movieDetail !== "popup")
    router.push(`/movie/${libId.value}/${e.ratingKey}`)
  else detail.value = { libId: libId.value, ratingKey: e.ratingKey }
}

// marcar la temporada entera (o la serie si vamos por «todos los episodios»):
// el servidor expande la clave a sus capítulos
const seasonBusy = ref(false)
async function markSeason(watched) {
  seasonBusy.value = true
  try {
    // en modo «todos los episodios» el botón habla de la serie entera
    const whole = allMode.value
    await bulkWatch(libId.value, [whole ? showKey.value : seasonKey.value], watched)
    // si la serie estaba marcada entera por VASS y desmarcamos solo una
    // temporada, el marcador de la serie tiene que caer
    if (!watched && !whole) {
      const sk = plexKey(libId.value, showKey.value)
      if (watchOf(sk)?.completed) await markUnseen(sk)
    }
  } finally { seasonBusy.value = false }
}

// visto/no visto suelto desde la fila del episodio
async function toggleEp(e) {
  const key = epKey(e)
  if (epSeen(e)) {
    await markUnseen(key)
    // si la temporada o la serie estaban marcadas enteras por VASS, ya no lo están
    for (const mk of [seasonKey.value, showKey.value].map((k) => plexKey(libId.value, k))) {
      if (watchOf(mk)?.completed) await markUnseen(mk)
    }
  } else {
    await markSeen({ itemKey: key, kind: 'episode', title: e.title || '',
                     duration: Math.round((e.duration || 0) / 1000) })
  }
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <template v-if="season">
      <!-- cabecera de temporada -->
      <div class="album-head">
        <div class="album-poster">
          <img v-if="poster" :src="poster" :alt="season.title"
               @error="broken.add('poster')" />
          <div v-else class="poster-fallback">
            <v-icon size="40">mdi-television-classic</v-icon>
          </div>
        </div>
        <div class="album-info">
          <v-btn icon variant="text" size="small" class="mb-1"
                 :title="t('tmdbd.back')" @click="goBack">
            <v-icon>mdi-arrow-left</v-icon>
          </v-btn>
          <h1 class="album-title">
            <ProviderBadge text :provider="prov" />{{ season.title }}</h1>
          <div class="album-sub album-link" :title="show?.title"
               @click="router.push(`/series/${libId}/${showKey}`)">
            {{ show?.title }}
          </div>
          <div class="album-meta">
            {{ metaLine }}
            <span v-if="rtS.tomato" class="rt-badge"
                  :title="`Tomatometer${rtS.avg ? ' · ' + rtS.avg + '/10' : ''}`">
              <BrandIcon brand="rt" :size="12" /> {{ rtS.tomato }}%
            </span>
            <span v-if="rtS.pop" class="rt-badge" title="Popcornmeter">
              <v-icon size="13" color="#f5c518">mdi-popcorn</v-icon>
              {{ rtS.pop }}%
            </span>
          </div>
          <div class="album-actions">
            <v-btn color="primary" variant="flat" prepend-icon="mdi-play"
                   :loading="playBusy" @click="playSeason">
              {{ t('series.play') }}
            </v-btn>
            <v-btn variant="outlined"
                   :prepend-icon="allMode ? 'mdi-filter-remove-outline' : 'mdi-filter-variant'"
                   @click="toggleAll">
              {{ allMode ? t('series.thisSeason') : t('series.allEpisodes') }}
            </v-btn>
            <v-btn variant="text" :loading="seasonBusy" prepend-icon="mdi-check-circle-outline"
                   :title="t('play.markSeen')" @click="markSeason(true)">
              {{ t('play.markSeen') }}
            </v-btn>
            <v-btn variant="text" :loading="seasonBusy" prepend-icon="mdi-eye-off-outline"
                   :title="t('play.markUnseen')" @click="markSeason(false)">
              {{ t('play.markUnseen') }}
            </v-btn>
          </div>
          <p v-if="tmdbSeason?.overview || show?.summary" class="album-summary">
            {{ tmdbSeason?.overview || show?.summary }}
          </p>
        </div>
      </div>

      <!-- episodios -->
      <div class="section-head">
        {{ t('series.episodes') }}
        <span class="section-count">· {{ (allMode ? leaves : episodes).length }}</span>
      </div>
      <template v-for="g in groups" :key="g.n">
        <div v-if="allMode" class="group-head">
          {{ g.title || t('series.seasonN', { n: g.n }) }}
        </div>
        <div v-for="e in g.episodes" :key="e.ratingKey" class="ep-row"
             @click="openEp(e)">
          <div class="ep-still">
            <img v-if="stillOf(e, g.useTmdb)" :src="stillOf(e, g.useTmdb).url"
                 loading="lazy" :alt="e.title"
                 @error="broken.add(`${stillOf(e, g.useTmdb).tag}${e.ratingKey}`)" />
            <div v-else class="poster-fallback"><v-icon size="20">mdi-play-box-outline</v-icon></div>
            <span v-if="!epSeen(e)" class="ep-unseen" :title="t('series.unwatched')" />
            <div v-if="epPct(e)" class="watch-progress">
              <div :style="{ width: epPct(e) + '%' }" />
            </div>
            <v-icon v-if="epSeen(e)" size="16" class="ep-seen"
                    color="success" fill="currentColor">mdi-check-circle</v-icon>
          </div>
          <div class="ep-main">
            <div class="ep-title">
              <span class="ep-num">{{ e.index }}</span>
              <span class="text-truncate">{{ e.title }}</span>
            </div>
            <div class="ep-meta">
              {{ [airFor(e, g.useTmdb), fmtDuration(e.duration)].filter(Boolean).join(' · ') }}
            </div>
            <div v-if="summaryFor(e, g.useTmdb)" class="ep-summary">
              {{ summaryFor(e, g.useTmdb) }}
            </div>
          </div>
          <v-btn icon size="x-small" variant="text" class="ep-mark"
                 :title="t(epSeen(e) ? 'play.markUnseen' : 'play.markSeen')"
                 @click.stop="toggleEp(e)">
            <v-icon size="17" :color="epSeen(e) ? 'success' : 'grey'">
              {{ epSeen(e) ? 'mdi-eye' : 'mdi-eye-off-outline' }}
            </v-icon>
          </v-btn>
          <v-icon size="16" class="ep-chev">mdi-chevron-right</v-icon>
        </div>
      </template>
    </template>

    <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.empty') }}
    </div>

    <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
  </div>
</template>

<style scoped>
.album-head { display: flex; gap: 26px; align-items: flex-end; padding: 8px 0 4px; }
.album-poster {
  flex: none; width: 170px; aspect-ratio: 2 / 3;
  border-radius: 10px; overflow: hidden; background: rgb(var(--v-theme-surface));
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
}
.album-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.album-info { min-width: 0; }
.album-title { font-size: 1.7rem; font-weight: 700; line-height: 1.15; }
.album-sub { margin-top: 4px; font-size: 14px; color: #c9c9c9; }
.album-link { cursor: pointer; width: fit-content; }
.album-link:hover { color: #03a9f4; text-decoration: underline; }
.album-meta { margin-top: 4px; font-size: 13px; color: rgba(var(--v-theme-on-surface), 0.62); }
.album-actions { display: flex; align-items: center; gap: 10px; margin-top: 14px; }
.album-summary { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9; max-width: 760px; }

.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 10px; }
.section-count { color: rgba(var(--v-theme-on-surface), 0.62); font-weight: 400; font-size: 0.95rem; }
.group-head {
  font-size: 13px; font-weight: 600; color: rgba(var(--v-theme-on-surface), 0.62);
  text-transform: uppercase; letter-spacing: 0.05em;
  margin: 18px 0 6px; padding-bottom: 4px; border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.12);
}

.ep-row {
  display: flex; gap: 16px; align-items: flex-start;
  padding: 8px; border-radius: 10px; cursor: pointer;
}
.ep-row:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.ep-still {
  position: relative; flex: none;
  width: 156px; aspect-ratio: 16 / 9;
  border-radius: 8px; overflow: hidden; background: rgb(var(--v-theme-surface));
}
.ep-still img { width: 100%; height: 100%; object-fit: cover; display: block; }
.ep-unseen {
  position: absolute; top: 6px; right: 6px;
  width: 8px; height: 8px; border-radius: 50%;
  background: #03a9f4; box-shadow: 0 0 6px rgba(3, 169, 244, 0.8);
}
.ep-seen { position: absolute; top: 4px; right: 4px; filter: drop-shadow(0 1px 3px #000); }
.watch-progress {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 4px;
  background: #ffffff40;
}
.watch-progress > div {
  height: 100%;
  background: #03a9f4;
}
.ep-main { flex: 1; min-width: 0; }
.ep-title { display: flex; align-items: baseline; gap: 8px; font-size: 14.5px; min-width: 0; }
.ep-num { color: rgba(var(--v-theme-on-surface), 0.62); font-variant-numeric: tabular-nums; flex: none; }
.ep-meta { margin-top: 2px; font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.ep-summary {
  margin-top: 4px; font-size: 13px; color: #b8b8b8; line-height: 1.45;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}
.ep-chev { margin-top: 8px; }

@media (max-width: 700px) {
  .album-head { flex-direction: column; align-items: flex-start; gap: 16px; }
  .album-poster { width: 130px; }
  .ep-still { width: 110px; }
  .ep-summary { display: none; }
}

.rt-badge {
  display: inline-flex; align-items: center; gap: 3px; margin-left: 8px;
  font-size: 12px; font-weight: 600; color: #e8e8e8;
  background: rgba(0, 0, 0, 0.35); border-radius: 6px; padding: 1px 6px;
}
</style>
