<script setup>
// Ficha TMDB a pantalla completa (ruta /tmdb/:kind/:tmdbId): lo que se abre
// al pinchar una recomendación que NO tienes en librerías. Sinopsis, estado
// de la serie (en emisión / finalizada / cancelada / esperando temporada),
// temporadas con episodios, valoraciones (TMDB siempre; IMDb y RT si hay
// clave OMDb) y, con Seerr configurado, un salto a su ficha en Seerr.
// También sirve, con props, de cuerpo de la ficha de una emisión (AiringView):
// entonces la ruta es /airing/… y arriba va la banda del canal con su botón.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { gsettings } from '../lib/settings'
import { toolbarTitle, toolbarIcon, crumbs } from '../lib/toolbar'
import { useSeriesState } from '../lib/libstate'
import BrandIcon from '../components/BrandIcon.vue'
import ChannelPlayButton from '../components/ChannelPlayButton.vue'
import CastRow from '../components/CastRow.vue'

const props = defineProps({
  kind: String,               // 'movie' | 'tv'; sin props mandan los params
  tmdbId: [String, Number],
  airing: Object,             // emisión (program + canal): banda + botón poner
  episode: Object,            // ficha TMDB del episodio si la EPG lo identifica
})

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()

const kind = computed(() => (props.kind || route.params.kind) === 'movie'
  ? 'movie' : 'tv')
const tmdbId = computed(() => Number(props.tmdbId ?? route.params.tmdbId))

const d = ref(null)
const ratings = ref({})
const inLib = ref(null)        // {library_id, ratingKey} si ya la tienes;
                               // library_id null si está en Plex sin dar de alta
const addingLib = ref(false)
const seerr = ref({ configured: false, requested: false })
const loading = ref(true)
const failed = ref(false)   // la ficha no cargó (TMDB calló): error con reintento
const openSeason = ref(null)   // nº de temporada desplegada
const seasonEps = ref({})      // n → episodios TMDB
// temporadas que tengo en mi librería: { n: ratingKey } si la serie está
// dada de alta; la ficha TMDB (la de la emisión) las marca y salta a ellas
const libSeasons = ref(null)
const libState = useSeriesState()
// ¿la tienes… pero a medias? La banda entonces dice «Parcialmente
// descargada» en vez de «En tu biblioteca» (el marco ya lo dice a gritos)
const halfOwned = (id) => libState.states[id]?.complete === false
// El color del marco de un golpe de ojo: azul al día (esperando temporada),
// lila si faltan, verde si está finalizada y entera, naranja si la cancelaron
// teniéndola entera, rojo si la cancelaron con temporadas que quizá no salgan
function frameClass(id) {
  const st = libState.states[id]
  if (!st) return {}
  if (st.state === 'canceled') return { canceled: st.complete, 'dead-partial': !st.complete }
  if (st.state === 'airing') return { ongoing: st.complete, partial: !st.complete }
  return { partial: !st.complete }   // ended: entera es el verde de siempre
}
const recs = ref([])           // relacionadas (TMDB)
const recsIn = ref({})         // tmdb_id → copia en biblioteca

const isTv = computed(() => kind.value === 'tv')
// título e icono desde el primer fotograma: el meta de la ruta /tmdb/… dice
// «Discover», pero lo que se va a ver es una serie o una peli (o la banda de
// una emisión). Ojo: Vue corre el `unmounted` de la vista vieja DESPUÉS del
// setup de la nueva (es un efecto post-render), así que la limpieza solo
// borra lo que sigue siendo suyo: si no, barrería el título que la nueva
// vista acaba de fijar y el meta (Discover) volvería a asomar
let myTitle = ''
let myIcon = ''
let myCrumbs = []
let disposed = false
watch([kind, () => props.airing], () => {
  myTitle = toolbarTitle.value = props.airing ? t('guide.title')
                                : t(isTv.value ? 'nav.shows' : 'nav.movies')
  myIcon = toolbarIcon.value = props.airing || isTv.value ? 'tv-minimal' : 'clapperboard'
}, { immediate: true })
// ficha de este título en Seerr: pedir desde allí, que sabe qué calidad
// pedirte y con quién hablar; aquí solo llevamos al usuario hasta la puerta
const seerrHref = computed(() => {
  const base = (gsettings.value.seerrUrl || '').replace(/\/+$/, '')
  if (!base || !seerr.value.configured) return ''
  return `${base}/${isTv.value ? 'tv' : 'movie'}/${tmdbId.value}`
})
function goBack() {
  // la flecha de siempre: si hay historial, atrás; si no, a la lista
  if (window.history.state?.back) router.back()
  else if (props.airing) router.push(guideTo)
  else router.push(isTv.value ? '/series' : '/movies')
}
const guideTo = `/browse/darr/${props.airing?.src_id}/guide`
// reloj vivo para el directo y la cuenta atrás de la banda de emisión
const nowT = ref(Date.now())
let tickT = null
// banda de la emisión: cuándo, directo y botón de poner
const hm = (iso) => (iso ? new Date(iso).toLocaleTimeString(locale.value,
  { hour: '2-digit', minute: '2-digit' }) : '')
const airWhen = computed(() => {
  const a = props.airing
  if (!a) return ''
  const d = new Date(a.start).toLocaleDateString(locale.value,
    { weekday: 'short', day: 'numeric', month: 'short' })
  return `${d} · ${hm(a.start)} – ${hm(a.end)}`
})
const airLive = computed(() => {
  const a = props.airing
  if (!a) return false
  const n = nowT.value
  return new Date(a.start).getTime() <= n && n < new Date(a.end).getTime()
})
// cuenta atrás: el botón de poner solo tiene sentido en directo; mientras
// queda, un aviso de cuánto falta (el DVR para grabar es un TODO)
const airStartsIn = computed(() => {
  const a = props.airing
  if (!a) return ''
  const mins = Math.round((new Date(a.start).getTime() - nowT.value) / 60000)
  if (mins <= 0 || mins >= 24 * 60) return ''
  return mins < 60
    ? t('airing.inMin', { n: mins })
    : t('airing.inHour', { h: Math.floor(mins / 60), m: mins % 60 })
})
const airTE = computed(() => {
  const a = props.airing
  if (!a) return ''
  if (a.season && a.episode) return `T${a.season} · E${a.episode}`
  return a.season ? `T${a.season}` : (a.episode ? `E${a.episode}` : '')
})
// nombre del capítulo: el TMDB si lo hay (más limpio), si no el de la EPG
const epTitle = computed(() => props.episode?.title || props.airing?.sub_title || '')
// sinopsis: manda la del episodio (TMDB o EPG); la de la serie se ve por TMDB
const epOverview = computed(() =>
  props.episode?.overview || props.airing?.description || '')
const heroBg = computed(() => d.value?.backdrop || '')
const metaLine = computed(() => {
  const x = d.value || {}
  const bits = []
  if (x.year) bits.push(x.year)
  if (isTv.value) {
    if (x.n_seasons) bits.push(t('series.seasonsN', { n: x.n_seasons }))
    if (x.n_episodes) bits.push(t('series.episodesN', { n: x.n_episodes }))
  }
  if (x.runtime) bits.push(t('tmdbd.runtimeMin', { n: x.runtime }))
  if (x.creators?.length) bits.push(x.creators.join(', '))
  else if (x.director) bits.push(x.director)
  return bits.filter(Boolean).join(' · ')
})

// estado de la serie: TMDB dice «Returning Series» tanto de las vivas como
// de las renovadas-pero-sin-fecha; la pista extra es el episodio próximo
const status = computed(() => {
  const s = d.value?.status || ''
  if (!isTv.value) return null
  if (s === 'Canceled') return { key: 'canceled', color: 'error', icon: 'mdi-close-octagon' }
  if (s === 'Ended') return { key: 'ended', color: 'grey', icon: 'mdi-check-decagram' }
  if (s === 'Planned' || s === 'In Production')
    return { key: 'producing', color: 'blue', icon: 'mdi-hammer-wrench' }
  if (d.value?.next_ep) return { key: 'airing', color: 'success', icon: 'mdi-broadcast' }
  if (d.value?.last_ep) return { key: 'waiting', color: 'amber', icon: 'mdi-hourglass-top' }
  return null
})

const ratingChips = computed(() => {
  const out = []
  const id = d.value?.imdb_id
  if (d.value?.rating)
    out.push({ brand: 'tmdb', label: 'TMDB',
               href: `https://www.themoviedb.org/${isTv.value ? 'tv' : 'movie'}/${tmdbId.value}`,
               score: Number(d.value.rating).toFixed(1),
               sub: d.value.vote_count ? t('tmdbd.votesN', { n: d.value.vote_count }) : '' })
  if (ratings.value.imdb)
    out.push({ brand: 'imdb', label: 'IMDb',
               href: id ? `https://www.imdb.com/title/${id}/` : '',
               score: ratings.value.imdb.score, sub: ratings.value.imdb.votes })
  if (ratings.value.rt)
    out.push({ brand: 'rt', label: 'Rotten Tomatoes',
               href: ratings.value.rt.url || '',
               score: ratings.value.rt.score,
               sub: ratings.value.rt.avg ? ratings.value.rt.avg + '/10' : '' })
  return out
})

async function loadSeason(n) {
  if (seasonEps.value[n]) return
  try {
    seasonEps.value[n] = await api.get(`/api/tmdb/tv/${tmdbId.value}/season/${n}`,
                                       { lang: locale.value })
  } catch { seasonEps.value[n] = { episodes: [] } }
}
function toggleSeason(n) {
  openSeason.value = openSeason.value === n ? null : n
  if (openSeason.value === n) loadSeason(n)
}
// temporada local: si la tengo, el clic lleva a la ficha de la librería
// (episodios reproducibles); si no, se despliega la lista TMDB de siempre
function goSeason(n) {
  const rk = libSeasons.value?.[n]
  if (rk && inLib.value?.library_id) {
    router.push(`/series/${inLib.value.library_id}/${inLib.value.ratingKey}/season/${rk}`)
    return
  }
  toggleSeason(n)
}
// { n: ratingKey } de las temporadas que hay en mi librería (null = no está)
async function loadLibSeasons() {
  libSeasons.value = null
  const l = inLib.value
  if (!isTv.value || !l?.library_id || !l?.ratingKey) return
  try {
    const kids = await api.get(`/api/libraries/${l.library_id}/children/${l.ratingKey}`,
                               { lang: locale.value })
    const map = {}
    for (const s of kids) if (s.index != null) map[s.index] = String(s.ratingKey)
    if (!disposed) libSeasons.value = map
  } catch { /* sin hijos: la ficha queda como siempre */ }
}

// Palomímetro y Tomatometer por temporada: los raspa RT uno por uno, en
// tandas de a tres para no atosigarles; cada fila se rellena al llegar.
const rtS = ref({})   // n → {tomato, avg, pop}
async function loadRtSeasons() {
  rtS.value = {}
  if (!isTv.value || !ratings.value.rt?.url) return
  const queue = (d.value?.seasons || [])
    .map((s) => s.season).filter((n) => n > 0)
  async function worker() {
    while (queue.length) {
      const n = queue.shift()
      try {
        const r = await api.get(`/api/tmdb/ratings/tv/${tmdbId.value}/season/${n}`)
        if (r && (r.tomato || r.pop)) rtS.value = { ...rtS.value, [n]: r }
      } catch { /* sin RT para esa temporada */ }
    }
  }
  await Promise.all(Array.from({ length: 3 }, worker))
}

async function load() {
  loading.value = true
  failed.value = false
  d.value = null
  ratings.value = {}
  inLib.value = null
  seerr.value = { configured: false, requested: false }
  openSeason.value = null
  seasonEps.value = {}
  libSeasons.value = null
  recs.value = []
  recsIn.value = {}
  const lang = locale.value
  try {
    const path = isTv.value ? `/api/tmdb/tv/${tmdbId.value}`
                            : `/api/tmdb/movie/${tmdbId.value}`
    const [det, rat, libs, se, rec] = await Promise.all([
      api.get(path, { lang }),
      api.get(`/api/tmdb/ratings/${kind.value}/${tmdbId.value}`,
              { lang }).catch(() => ({})),
      api.get('/api/inlibrary',
              isTv.value ? { tv: tmdbId.value } : { movie: tmdbId.value })
        .catch(() => ({})),
      api.get('/api/seerr/status',
              { kind: kind.value, tmdb_id: tmdbId.value }).catch(() => ({})),
      api.get(`/api/tmdb/${kind.value}/${tmdbId.value}/recommendations`,
              { lang }).catch(() => []),
    ])
    if (!det) throw new Error('ficha vacía')   // 200 con cuerpo vacío: no es
    d.value = det                              // un «no existe», es un fallo
    ratings.value = rat || {}
    inLib.value = libs[`${kind.value}:${tmdbId.value}`] || null
    seerr.value = se || { configured: false }
    recs.value = rec || []
    loadLibSeasons()
    if (isTv.value) libState.check([[tmdbId.value, inLib.value?.seasons]])
    if (recs.value.length)   // cuáles de las relacionadas ya tienes (banda verde)
      api.get('/api/inlibrary',
              isTv.value ? { tv: recs.value.map((r) => r.tmdb_id).join(',') }
                         : { movie: recs.value.map((r) => r.tmdb_id).join(',') })
        .then((m) => {
          recsIn.value = m || {}
          if (isTv.value)
            libState.check(recs.value.map((r) =>
              [r.tmdb_id, recsIn.value[`tv:${r.tmdb_id}`]?.seasons]))
        }).catch(() => {})
    // (título e icono ya los fijó el watch de arriba, al montar)
    if (disposed) return
    myCrumbs = props.airing
      ? [{ title: t('guide.title'), to: guideTo }, { title: det?.title || '' }]
      : [{ title: t(isTv.value ? 'nav.shows' : 'nav.movies'),
          to: isTv.value ? '/series' : '/movies' }, { title: det?.title || '' }]
    crumbs.value = myCrumbs
    loadRtSeasons()   // los badges de temporada van llegando solos
  } catch {
    d.value = null
    failed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(() => {
  load()
  if (props.airing)
    tickT = setInterval(() => { nowT.value = Date.now() }, 30000)
})
watch([kind, tmdbId], load)
onUnmounted(() => {
  disposed = true
  clearInterval(tickT)
  // solo borro lo que sigue siendo mío (ver el watch del título): la limpieza
  // llega tarde por naturaleza y no debe tumbar lo que fijó la vista entrante
  if (toolbarTitle.value === myTitle) toolbarTitle.value = ''
  if (toolbarIcon.value === myIcon) toolbarIcon.value = ''
  if (crumbs.value === myCrumbs) crumbs.value = []
})

function openInLibrary() {
  const l = inLib.value
  if (!l) return
  const base = l.library_id !== undefined && isTv.value
    ? `/series/${l.library_id}/${l.ratingKey}`
    : `/movie/${l.library_id}/${l.ratingKey}`
  router.push(base)
}

// está en el Plex pero en una sección que VASS no tiene dada de alta:
// un clic la añade y la ficha se recoloca sola (botón de reproducir ya)
const inLibHere = computed(() => !!(inLib.value && inLib.value.library_id != null))
const inLibPlex = computed(() => !!(inLib.value && inLib.value.library_id == null))
async function addSection() {
  if (!inLib.value?.ref) return
  addingLib.value = true
  try {
    await api.post('/api/plex/libraries', { refs: [inLib.value.ref] })
    await load()
  } catch { /* que el siguiente load lo cuente */ }
  finally { addingLib.value = false }
}

// los géneros llevan a la lista de la casa filtrada (los títulos de TMDB
// encajan con los de Plex tal cual en la mayoría de los casos)
function goGenre(g) {
  router.push({ path: isTv.value ? '/series' : '/movies', query: { genre: g } })
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <template v-if="d">
      <div class="hero">
        <div v-if="heroBg" class="hero-bg" :style="{ backgroundImage: `url(${heroBg})` }" />
        <div class="hero-fade" />
        <div class="back-btn" :title="t('tmdbd.back')" @click="goBack">
          <v-icon size="22">mdi-arrow-left</v-icon>
        </div>
        <!-- banda de la emisión: canal, cuándo y botón de poner (compacta,
             a la derecha de la flecha de atrás; la carátula va en el hero) -->
        <div v-if="airing" class="air-bar">
          <div class="air-when">
            <b class="air-ch-name">
              {{ [airing.channel,
                  airing.number != null ? String(airing.number) : null
              ].filter(Boolean).join(' · ') }}
            </b>
            <span>{{ airWhen }}</span>
            <span v-if="airTE" class="air-te">{{ airTE }}</span>
            <span v-if="airLive" class="air-live">{{ t('tv.live') }}</span>
          </div>
          <v-spacer />
          <!-- en directo: a poner el canal. Si aún queda: cuánto falta
               (grabación por DVR: TODO). Si ya salió: nada -->
          <ChannelPlayButton v-if="airLive" :src-id="airing.src_id"
                             :channel-id="airing.channel_id"
                             :channel-name="airing.channel" :subtitle="airing.title" />
          <span v-else-if="airStartsIn" class="air-soon" :title="airWhen">
            <v-icon size="14" class="me-1">mdi-clock-outline</v-icon>
            {{ airStartsIn }}
          </span>
        </div>
        <div class="hero-body">
          <div class="hero-poster">
            <img v-if="d.poster" :src="d.poster" :alt="d.title" />
            <div v-else class="poster-fallback"><v-icon size="40">mdi-image-outline</v-icon></div>
          </div>
          <div class="hero-info">
            <h1 class="hero-title">
              {{ d.title }}
              <v-chip v-if="status" size="small" variant="flat" :color="status.color"
                      class="status-chip" :title="d.status">
                <v-icon size="14" class="me-1">{{ status.icon }}</v-icon>
                {{ t('tmdbd.status.' + status.key) }}
              </v-chip>
            </h1>
            <div v-if="epTitle" class="hero-ep">{{ epTitle }}</div>
            <div class="hero-meta">{{ metaLine }}</div>
            <div class="hero-ratings">
              <a v-for="r in ratingChips" :key="r.label" class="rating-chip"
                 :href="r.href || undefined" target="_blank" rel="noopener"
                 :title="r.label">
                <BrandIcon :brand="r.brand" :size="15" />
                <b>{{ r.score }}</b>
                <span v-if="r.sub" class="rating-sub">{{ r.sub }}</span>
              </a>
              <a v-if="seerrHref" class="rating-chip" :href="seerrHref"
                 target="_blank" rel="noopener"
                 :title="t(seerr.requested ? 'tmdbd.alreadyRequested' : 'tmdbd.openInSeerr')">
                <BrandIcon brand="seerr" :size="17" />
                <v-icon v-if="seerr.requested" size="13" color="success">mdi-check</v-icon>
              </a>
            </div>
            <div class="hero-actions">
              <v-btn v-if="inLibHere" color="primary" variant="flat"
                     prepend-icon="mdi-play" @click="openInLibrary">
                {{ t(isTv ? 'tmdbd.openInLibrary' : 'tmdbd.play') }}
              </v-btn>
              <template v-else-if="inLibPlex">
                <v-icon color="success" size="17">mdi-check-circle</v-icon>
                <span class="hero-note">
                  {{ t('tmdbd.inPlexNotAdded', { section: inLib.section }) }}
                </span>
                <v-btn size="small" variant="tonal" color="success"
                       :loading="addingLib" @click="addSection">
                  {{ t('tmdbd.addSection') }}
                </v-btn>
              </template>
              <span v-else class="hero-note">{{ t('tmdbd.notInLibrary') }}</span>
            </div>
            <div v-if="d.genres?.length" class="d-flex flex-wrap ga-1 mt-3">
              <v-chip v-for="g in d.genres" :key="g" size="small" variant="tonal"
                      class="genre-chip" :title="g" @click="goGenre(g)">
                {{ g }}
              </v-chip>
            </div>
            <p v-if="epOverview" class="hero-summary">{{ epOverview }}</p>
            <p v-else-if="d.overview" class="hero-summary">{{ d.overview }}</p>
            <p v-if="status?.key === 'airing' && d.next_ep?.air_date" class="hero-note">
              {{ t('tmdbd.nextEp', { ep: `T${d.next_ep.season} · E${d.next_ep.episode}`,
                                    date: d.next_ep.air_date }) }}
            </p>
          </div>
        </div>
      </div>

      <!-- reparto (créditos TMDB), como en las fichas de las pelis propias -->
      <template v-if="d.cast?.length">
        <div class="section-head">{{ t('tmdbd.cast') }}</div>
        <CastRow :cast="d.cast" />
      </template>

      <!-- temporadas TMDB (expandibles con sus episodios) -->
      <template v-if="isTv && d.seasons?.length">
        <div class="section-head">{{ t('series.seasons') }}</div>
        <div v-if="libSeasons && d.seasons?.length" class="section-sub mb-2">
          {{ t('series.missingOf', {
               have: d.seasons.filter(x => x.season && libSeasons[x.season] != null).length,
               total: d.seasons.filter(x => x.season > 0).length }) }}
        </div>
        <div v-for="s in d.seasons.filter(x => (x.season || 0) > 0)" :key="s.season">
          <div class="season-row" @click="goSeason(s.season)">
            <div class="season-cover">
              <img v-if="s.poster" :src="s.poster" loading="lazy" :alt="s.title" />
              <div v-else class="poster-fallback"><v-icon size="22">mdi-television-classic</v-icon></div>
            </div>
            <div class="season-main">
              <div class="season-title">
                {{ s.title || t('series.seasonN', { n: s.season }) }}
                <v-chip v-if="libSeasons?.[s.season]" size="x-small" color="success"
                        variant="tonal" class="ms-2">
                  <v-icon start size="12">mdi-check-circle</v-icon>{{ t('series.inLibrary') }}
                </v-chip>
                <v-chip v-else-if="libSeasons" size="x-small" color="error"
                        variant="outlined" class="ms-2">{{ t('series.missingBadge') }}</v-chip>
              </div>
              <div class="season-sub">
                {{ [s.air_date?.slice(0, 4),
                    s.episode_count ? t('series.episodesN', { n: s.episode_count }) : ''
                ].filter(Boolean).join(' · ') }}
                <span v-if="rtS[s.season]?.tomato" class="rt-badge"
                      :title="`Tomatometer${rtS[s.season].avg ? ' · ' + rtS[s.season].avg + '/10' : ''}`">
                  <BrandIcon brand="rt" :size="12" /> {{ rtS[s.season].tomato }}%
                </span>
                <span v-if="rtS[s.season]?.pop" class="rt-badge"
                      title="Popcornmeter">
                  <v-icon size="13" color="#f5c518">mdi-popcorn</v-icon>
                  {{ rtS[s.season].pop }}%
                </span>
              </div>
              <div v-if="s.overview" class="season-overview text-truncate-2">{{ s.overview }}</div>
            </div>
            <v-icon size="16">{{ openSeason === s.season ? 'mdi-chevron-up' : 'mdi-chevron-down' }}</v-icon>
          </div>
          <div v-if="openSeason === s.season" class="ep-list">
            <v-progress-linear v-if="!seasonEps[s.season]" indeterminate density="compact" />
            <div v-for="e in seasonEps[s.season]?.episodes || []" :key="e.episode"
                 class="ep-row">
              <div class="ep-still">
                <img v-if="e.still" :src="e.still" loading="lazy" :alt="e.title" />
                <div v-else class="poster-fallback"><v-icon size="18">mdi-image-outline</v-icon></div>
              </div>
              <div class="ep-main">
                <div class="ep-title">
                  <span class="ep-num">E{{ e.episode }}</span> {{ e.title }}
                  <span v-if="e.air_date" class="ep-date">{{ e.air_date }}</span>
                </div>
                <div v-if="e.overview" class="ep-overview">{{ e.overview }}</div>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- colección: las otras pelis de la saga -->
      <template v-if="!isTv && d.collection?.parts?.length">
        <div class="section-head">{{ d.collection.name }}</div>
        <div class="rec-grid">
          <div v-for="p in d.collection.parts" :key="p.tmdb_id" class="rec-card"
               @click="router.push(`/tmdb/movie/${p.tmdb_id}`)">
            <div class="rec-img"><img :src="p.poster" loading="lazy" :alt="p.title" /></div>
            <div class="rec-title text-truncate">{{ p.title }}</div>
            <div class="rec-year">{{ p.year || '' }}</div>
          </div>
        </div>
      </template>
      <!-- relacionadas: lo mismo que en las fichas de serie propias -->
      <template v-if="recs.length">
        <div class="section-head">{{ t('tmdbd.related') }}</div>
        <div class="rec-grid">
          <div v-for="r in recs" :key="r.tmdb_id" class="rec-card"
               @click="router.push(`/tmdb/${kind}/${r.tmdb_id}`)">
            <div class="rec-img" :class="{ owned: recsIn[`${kind}:${r.tmdb_id}`],
                  ...frameClass(r.tmdb_id) }">
              <img :src="r.poster" loading="lazy" :alt="r.title" />
              <div v-if="recsIn[`${kind}:${r.tmdb_id}`]" class="rec-owned">
                <v-icon size="13">{{ halfOwned(r.tmdb_id) ? 'mdi-download' : 'mdi-check-circle' }}</v-icon>
                {{ t(halfOwned(r.tmdb_id) ? 'series.partiallyDownloaded' : 'series.inLibrary') }}
              </div>
            </div>
            <div class="rec-title text-truncate">{{ r.title }}</div>
            <div class="rec-year">{{ r.year || '' }}</div>
          </div>
        </div>
      </template>
    </template>

    <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
      <template v-if="failed">
        {{ t('tmdbd.loadFailed') }}
        <div class="mt-3">
          <v-btn size="small" variant="tonal" color="primary" @click="load">
            {{ t('tmdbd.retry') }}
          </v-btn>
        </div>
      </template>
      <template v-else>{{ t('browse.empty') }}</template>
    </div>
  </div>
</template>

<style scoped>
.hero {
  position: relative;
  border-radius: 12px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  min-height: 280px;
}
.hero-bg { position: absolute; inset: 0; background-size: cover; background-position: center 20%; }
.hero-fade {
  position: absolute; inset: 0;
  background: linear-gradient(180deg, rgba(24, 24, 24, 0.35) 0%,
    rgba(24, 24, 24, 0.82) 70%, #181818 100%);
}
.hero-body { position: relative; display: flex; gap: 26px; align-items: flex-end; padding: 28px; }
/* banda de emisión (ficha de un programa de la guía): compacta y despejada
   de la flecha de atrás */
.air-bar {
  position: relative; z-index: 2;
  display: flex; align-items: center; gap: 14px;
  padding: 16px 28px 0 64px;
}
.air-when {
  display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap;
  font-size: 13px; color: #c9c9c9; min-width: 0;
}
.air-ch-name { color: #fff; font-size: 14px; }
.air-te { color: #90caf9; font-weight: 600; }
.air-live {
  color: #ff8a80; font-size: 11px;
  text-transform: uppercase; letter-spacing: 0.4px;
}
.air-soon {
  display: inline-flex; align-items: center;
  font-size: 12.5px; color: #90caf9; cursor: default;
  background: rgba(0, 0, 0, 0.4); border-radius: 8px; padding: 5px 12px;
}
.hero-ep { margin-top: 6px; font-size: 14.5px; color: #e8e8e8; }
.hero-poster {
  flex: none; width: 170px; aspect-ratio: 2 / 3;
  border-radius: 10px; overflow: hidden; background: rgb(var(--v-theme-background));
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
}
.hero-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center; color: #4d4d4d;
}
.hero-info { min-width: 0; padding-bottom: 4px; }
.hero-title { font-size: 2rem; font-weight: 700; line-height: 1.15; }
.status-chip { vertical-align: 6px; margin-left: 10px; font-weight: 600; }
.hero-meta { margin-top: 6px; font-size: 13px; color: #c9c9c9; }
.hero-ratings { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 12px; }
.rating-chip {
  display: inline-flex; align-items: center; gap: 6px;
  background: rgba(0, 0, 0, 0.45); border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 8px; padding: 4px 10px; font-size: 13px;
  color: inherit; text-decoration: none;
}
a.rating-chip:hover { border-color: #03a9f4; color: #fff; }
.rating-chip b { font-size: 14px; }
.rating-sub { color: rgba(var(--v-theme-on-surface), 0.62); font-size: 11.5px; }
.hero-actions { display: flex; align-items: center; gap: 10px; margin-top: 16px; }
.hero-note { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.back-btn {
  position: absolute; top: 14px; left: 14px; z-index: 3;
  width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18);
  transition: background 0.15s;
}
.back-btn:hover { background: rgba(0, 0, 0, 0.8); }
.genre-chip { cursor: pointer; }
.genre-chip:hover { background: rgba(3, 169, 244, 0.3); color: #fff; }
.rt-badge {
  display: inline-flex; align-items: center; gap: 3px; margin-left: 8px;
  font-size: 12px; font-weight: 600; color: #e8e8e8;
  background: rgba(0, 0, 0, 0.35); border-radius: 6px; padding: 1px 6px;
}
.rec-img.owned { outline: 2px solid #4caf50; outline-offset: -2px; }
.rec-owned {
  position: absolute; left: 0; right: 0; bottom: 0; z-index: 2;
  display: flex; align-items: center; gap: 4px;
  padding: 3px 6px; font-size: 11px; font-weight: 600; color: #fff;
  background: rgba(46, 125, 50, 0.92);
}
.hero-summary { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9; max-width: 760px; }

.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 10px; }
.season-row { display: flex; align-items: center; gap: 14px; padding: 8px; border-radius: 8px; cursor: pointer; }
.season-row:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.season-cover { width: 56px; height: 84px; flex: none; border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface)); }
.season-cover img { width: 100%; height: 100%; object-fit: cover; display: block; }
.season-main { flex: 1; min-width: 0; }
.season-title { font-size: 14.5px; }
.season-sub { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.season-overview { font-size: 12px; color: #8f8f8f; margin-top: 2px; }
.text-truncate-2 {
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}
.ep-list { padding: 0 8px 10px 78px; }
.ep-row { display: flex; gap: 12px; padding: 8px 0; border-bottom: 1px solid #262626; }
.ep-row:last-child { border-bottom: none; }
.ep-still { width: 92px; aspect-ratio: 16 / 9; flex: none; border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface)); }
.ep-still img { width: 100%; height: 100%; object-fit: cover; display: block; }
.ep-main { min-width: 0; }
.ep-title { font-size: 13.5px; }
.ep-num { color: #03a9f4; font-weight: 600; margin-right: 4px; }
.ep-date { color: #8f8f8f; font-size: 11.5px; margin-left: 8px; }
.ep-overview { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); margin-top: 2px; }

.rec-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(150px, 46vw), 1fr));
  gap: 18px 14px;
}
.rec-card { cursor: pointer; min-width: 0; }
.rec-img {
  aspect-ratio: 2 / 3; border-radius: 8px; overflow: hidden;
  background: rgb(var(--v-theme-surface)); transition: transform 0.15s, box-shadow 0.15s;
}
.rec-card:hover .rec-img { transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5); }
/* marcos de posesión: lila = la tienes a medias (faltan temporadas),
   rojo = la serie terminó o canceló: ya no va a crecer más */
.rec-img.ongoing { outline-color: #2196f3; }
.rec-img.partial { outline-color: #7c4dff; }
.rec-img.canceled { outline-color: #ff9800; }
.rec-img.dead-partial { outline-color: #ef5350; }
.rec-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.rec-title { margin-top: 8px; font-size: 13.5px; }
.rec-year { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }

@media (max-width: 700px) {
  .hero-body { flex-direction: column; align-items: flex-start; gap: 16px; padding: 20px; }
  .hero-poster { width: 130px; }
  .ep-list { padding-left: 8px; }
  .air-bar { padding: 14px 20px 0 60px; flex-wrap: wrap; }
}
</style>
