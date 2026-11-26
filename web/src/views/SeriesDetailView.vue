<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl } from '../lib/plex'
import { toolbarCrumb, crumbs } from '../lib/toolbar'
import { plexKey, seenFor, resumeAt, bulkWatch } from '../lib/watch'
import { gsettings } from '../lib/settings'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import ProviderBadge from '../components/ProviderBadge.vue'
import BrandIcon from '../components/BrandIcon.vue'

// La ficha de artista de MA, versión Serie: cabecera con fanart, metadatos y
// géneros; temporadas (como los álbumes); series relacionadas (TMDB); y al
// final, de dónde sale cada dato (Detalles del proveedor).

const props = defineProps({ libId: String, showKey: String })
const { t, locale } = useI18n()
const router = useRouter()
const route = useRoute()

const libId = computed(() => Number(route.params.libId))
const showKey = computed(() => String(route.params.showKey))

const show = ref(null)
const seasons = ref([])
const libInfo = ref(null)
const tmdb = ref(null)
const recs = ref([])
const favorites = ref([])
const detail = ref(null)      // { libId, ratingKey } → ItemDetailDialog
const loading = ref(true)
const playBusy = ref(false)
const broken = ref(new Set())

const favKey = computed(() => `plex:${libId.value}:${showKey.value}`)
const favKeys = computed(() => new Set(favorites.value.map((f) => f.item_key)))
const isFav = computed(() => favKeys.value.has(favKey.value))

const tmdbId = computed(() => {
  const g = (show.value?.guids || []).find((x) => x.startsWith('tmdb://'))
  return g ? Number(g.slice(7)) : null
})

const heroBg = computed(() => {
  if (show.value?.art) return imgUrl(libId.value, show.value.art)
  if (tmdb.value?.backdrop) return tmdb.value.backdrop
  return ''
})
const poster = computed(() => {
  if (show.value?.thumb && !broken.value.has('poster'))
    return imgUrl(libId.value, show.value.thumb)
  return tmdb.value?.poster || ''
})

const metaLine = computed(() => {
  const s = show.value || {}
  const bits = []
  if (s.year) bits.push(s.year)
  if (seasons.value.length) bits.push(t('series.seasonsN', { n: seasons.value.length }))
  if (s.leafCount) bits.push(t('series.episodesN', { n: s.leafCount }))
  if (s.contentRating) bits.push(s.contentRating)
  if (s.rating) bits.push(`★ ${Number(s.rating).toFixed(1)}`)
  return bits.join(' · ')
})

const genres = computed(() =>
  show.value?.genre?.length ? show.value.genre : (tmdb.value?.genres || []))

// temporadas Plex enriquecidas con lo que sepa TMDB (póster y sinopsis)
const seasonRows = computed(() =>
  seasons.value.map((s, i) => {
    const n = s.index ?? i + 1
    return { ...s, n, ts: tmdb.value?.seasons?.find((x) => x.season === n) }
  }))

// --- valoraciones externas: mismos chips que en la ficha TMDB ---
const ratings = ref({})
const ratingChips = computed(() => {
  const out = []
  const id = tmdb.value?.imdb_id
  if (tmdb.value?.rating)
    out.push({ brand: 'tmdb', label: 'TMDB',
               href: `https://www.themoviedb.org/tv/${tmdbId.value}`,
               score: Number(tmdb.value.rating).toFixed(1),
               sub: tmdb.value.vote_count
                 ? t('tmdbd.votesN', { n: tmdb.value.vote_count }) : '' })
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

// Tomatometer y Palomimeter por temporada, en tandas de tres (igual que en
// la ficha externa): cada fila se rellena al llegar
const rtS = ref({})
async function loadRtSeasons() {
  rtS.value = {}
  if (!tmdbId.value || !ratings.value.rt?.url) return
  const queue = seasonRows.value.map((s) => s.n).filter((n) => n > 0)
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

function goBack() {
  if (window.history.state?.back) router.back()
  else router.push('/series')
}

const providerRows = computed(() => {  const rows = []
  const l = libInfo.value
  if (l) {
    rows.push({
      icon: 'mdi-plex',
      title: `Plex Media Server Library (${l.server || l.title})`,
      badge: t('series.libraryBadge'),
      uri: `plex://${l.machine_id || '?'}/library/metadata/${showKey.value}`,
    })
  }
  rows.push({
    icon: 'mdi-database',
    title: t('series.vaLibrary'),
    uri: `library://series/${showKey.value}`,
  })
  if (tmdbId.value) {
    rows.push({
      icon: 'mdi-tmdb', title: 'TMDB',
      uri: `https://www.themoviedb.org/tv/${tmdbId.value}`, link: true,
    })
  }
  return rows
})

async function load() {
  loading.value = true
  tmdb.value = null
  recs.value = []
  try {
    const [item, kids, libs, favs] = await Promise.all([
      api.get(`/api/libraries/${libId.value}/item/${showKey.value}`, { lang: locale.value }),
      api.get(`/api/libraries/${libId.value}/children/${showKey.value}`, { lang: locale.value }),
      api.get('/api/libraries'),
      api.get('/api/favorites').catch(() => []),
    ])
    show.value = item
    seasons.value = kids
    favorites.value = favs
    libInfo.value = libs.find((x) => x.id === libId.value) || null
    toolbarCrumb.value = item.title || ''
    crumbs.value = [{ title: t('nav.shows'), to: '/series' },
                    { title: item.title || '' }]
    const g = (item.guids || []).find((x) => x.startsWith('tmdb://'))
    if (g) {
      const id = Number(g.slice(7))
      const lang = locale.value
      tmdb.value = await api.get(`/api/tmdb/tv/${id}`, { lang }).catch(() => null)
      recs.value = (await api.get(`/api/tmdb/tv/${id}/recommendations`,
        { lang }).catch(() => [])) || []
      checkInLib()
      ratings.value = await api.get('/api/tmdb/ratings/tv/' + id, { lang })
        .catch(() => ({}))
      loadRtSeasons()   // los badges de temporada van llegando solos
    }
  } catch {
    show.value = null
  } finally {
    loading.value = false
  }
}
onMounted(load)
// de «relacionadas» a otra ficha: el componente se reutiliza
watch(() => [route.params.libId, route.params.showKey], load)
onUnmounted(() => { toolbarCrumb.value = ''; crumbs.value = [] })

async function toggleFav() {
  const it = show.value
  if (!it) return
  try {
    if (isFav.value) {
      await api.delete(`/api/favorites?item_key=${encodeURIComponent(favKey.value)}`)
    } else {
      await api.post('/api/favorites', { item_key: favKey.value, kind: 'show',
        title: it.title, year: it.year, thumb: it.thumb })
    }
    favorites.value = await api.get('/api/favorites').catch(() => favorites.value)
  } catch { /* qué hacer */ }
}

// «Reproducir» estilo MA, pero sabio: al primer episodio sin ver (según VA,
// con Plex de respaldo); si ya lo viste todo, al que tengas a medias; y si no,
// al último. La ficha del episodio hace el resto (y preguntará si reanudar).
async function playFirst() {
  playBusy.value = true
  try {
    const eps = await api.get(`/api/libraries/${libId.value}/leaves/${showKey.value}`,
                              { lang: locale.value })
    const seen = (e) => seenFor(plexKey(libId.value, e.ratingKey), !!e.viewCount)
    const ep = eps.find((e) => !seen(e))
      || eps.find((e) => resumeAt(plexKey(libId.value, e.ratingKey)) > 0)
      || eps[eps.length - 1]
    if (!ep) return
    if (gsettings.value.movieDetail !== "popup")
      router.push(`/movie/${libId.value}/${ep.ratingKey}`)
    else detail.value = { libId: libId.value, ratingKey: ep.ratingKey }
  } catch { /* qué hacer */ } finally {
    playBusy.value = false
  }
}

// marcar la serie entera como vista/no vista: el servidor expande la clave
// a todos sus episodios (allLeaves) y avisa a Plex de golpe
const markBusy = ref(false)
async function markShow(watched) {
  markBusy.value = true
  try { await bulkWatch(libId.value, [showKey.value], watched) }
  finally { markBusy.value = false }
}

function openSeason(s) {
  router.push(`/series/${libId.value}/${showKey.value}/season/${s.ratingKey}`)
}

// visto/no visto por temporada desde la ficha de la serie. El orden de
// preferencia: la fila VA de la temporada > la fila VA de la serie entera
// (marcar la serie pinta todas sus temporadas) > el parte Plex de la temporada
const seasonBusyKey = ref('')
function seasonSeen(s) {
  const plexDone = s.leafCount > 0 && (s.viewedLeafCount || 0) >= s.leafCount
  return seenFor(plexKey(libId.value, s.ratingKey),
                 seenFor(plexKey(libId.value, showKey.value), plexDone))
}
async function toggleSeason(s) {
  seasonBusyKey.value = s.ratingKey
  try {
    const was = seasonSeen(s)
    await bulkWatch(libId.value, [s.ratingKey], !was)
    // si la serie entera estaba marcada por VA, ya no lo está
    if (was) {
      const sk = plexKey(libId.value, showKey.value)
      if (watchOf(sk)?.completed) await markUnseen(sk)
    }
  } finally { seasonBusyKey.value = '' }
}

// los géneros de la ficha llevan a la lista filtrada por ese género
function goGenre(g) {
  router.push({ path: '/series', query: { genre: g } })
}

// minúsculas, sin acentos ni puntuación: «Star Wars:» ↔ «star wars»
const norm = (s) => (s || '').toLowerCase().normalize('NFD')
  .replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9 ]+/g, ' ')
  .replace(/\s+/g, ' ').trim()

// badge «en tu biblioteca» de las relacionadas: preguntamos de golpe por
// todos los tmdb_id (el servidor responde de su índice, sin buscar Plex por
// título: coincidencia exacta por guid, no el dedazo difuso de antes)
const inLib = ref({})
async function checkInLib() {
  if (!recs.value.length) return
  try {
    inLib.value = await api.get('/api/inlibrary',
      { tv: recs.value.map((r) => r.tmdb_id).join(',') })
  } catch { inLib.value = {} }
}

// relacionada que ya tienes → tu ficha; la que no → ficha TMDB (sinopsis,
// temporadas, valoraciones y el botón de pedir por Seerr si lo tienes)
function openRelated(r) {
  const hit = inLib.value[`tv:${r.tmdb_id}`]
  if (hit) router.push(`/series/${hit.library_id}/${hit.ratingKey}`)
  else router.push(`/tmdb/tv/${r.tmdb_id}`)
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <template v-if="show">
      <!-- cabecera con fanart -->
      <div class="hero">
        <div v-if="heroBg" class="hero-bg" :style="{ backgroundImage: `url(${heroBg})` }" />
        <div class="hero-fade" />
        <div class="back-btn" :title="t('tmdbd.back')" @click="goBack">
          <v-icon size="22">mdi-arrow-left</v-icon>
        </div>
        <div class="hero-body">
          <div class="hero-poster">
            <img v-if="poster" :src="poster" :alt="show.title"
                 @error="broken.add('poster')" />
            <div v-else class="poster-fallback">
              <v-icon size="40">mdi-television-classic</v-icon>
            </div>
          </div>
          <div class="hero-info">
            <h1 class="hero-title">
              <ProviderBadge text :provider="libInfo?.source_kind || 'other'" />{{ show.title }}</h1>
            <div class="hero-meta">{{ metaLine }}</div>
            <div v-if="ratingChips.length" class="hero-ratings">
              <a v-for="r in ratingChips" :key="r.label" class="rating-chip"
                 :href="r.href || undefined" target="_blank" rel="noopener"
                 :title="r.label">
                <BrandIcon :brand="r.brand" :size="15" />
                <b>{{ r.score }}</b>
                <span v-if="r.sub" class="rating-sub">{{ r.sub }}</span>
              </a>
            </div>
            <div class="hero-actions">
              <v-btn color="primary" variant="flat" prepend-icon="mdi-play"
                     :loading="playBusy" @click="playFirst">
                {{ t('series.play') }}
              </v-btn>
              <v-btn icon variant="text"
                     :color="isFav ? 'error' : undefined"
                     :title="t('series.favoritesOnly')" @click="toggleFav">
                <v-icon>{{ isFav ? 'mdi-heart' : 'mdi-heart-outline' }}</v-icon>
              </v-btn>
              <v-btn icon variant="text" :loading="markBusy"
                     :title="t('play.markSeen')" @click="markShow(true)">
                <v-icon>mdi-check-circle-outline</v-icon>
              </v-btn>
              <v-btn icon variant="text" :loading="markBusy"
                     :title="t('play.markUnseen')" @click="markShow(false)">
                <v-icon>mdi-eye-off-outline</v-icon>
              </v-btn>
            </div>
            <div v-if="genres.length" class="d-flex flex-wrap ga-1 mt-3">
              <v-chip v-for="g in genres" :key="g" size="small" variant="tonal"
                      class="genre-chip" :title="g" @click="goGenre(g)">
                {{ g }}
              </v-chip>
            </div>
            <p v-if="show.summary || tmdb?.overview" class="hero-summary">
              {{ show.summary || tmdb.overview }}
            </p>
          </div>
        </div>
      </div>

      <!-- temporadas (los «álbumes» de la serie) -->
      <div class="section-head">{{ t('series.seasons') }}</div>
      <div class="section-sub">{{ t('series.inLibrary') }}</div>
      <div v-for="s in seasonRows" :key="s.ratingKey" class="season-row"
           @click="openSeason(s)">
        <div class="season-cover">
          <img v-if="s.thumb" :src="imgUrl(libId, s.thumb)" loading="lazy" :alt="s.title" />
          <img v-else-if="s.ts?.poster" :src="s.ts.poster" loading="lazy" :alt="s.title" />
          <div v-else class="poster-fallback"><v-icon size="22">mdi-television-classic</v-icon></div>
        </div>
        <div class="season-main">
          <div class="season-title">{{ s.title }}</div>
          <div class="season-sub">
            {{ [t('series.seasonN', { n: s.n }),
                s.year || (s.ts?.air_date || '').slice(0, 4),
                s.leafCount ? t('series.episodesN', { n: s.leafCount })
                  : (s.ts?.episode_count ? t('series.episodesN', { n: s.ts.episode_count }) : ''),
            ].filter(Boolean).join(' · ') }}
            <span v-if="rtS[s.n]?.tomato" class="rt-badge"
                  :title="`Tomatometer${rtS[s.n].avg ? ' · ' + rtS[s.n].avg + '/10' : ''}`">
              <BrandIcon brand="rt" :size="12" /> {{ rtS[s.n].tomato }}%
            </span>
            <span v-if="rtS[s.n]?.pop" class="rt-badge" title="Popcornmeter">
              <v-icon size="13" color="#f5c518">mdi-popcorn</v-icon>
              {{ rtS[s.n].pop }}%
            </span>
          </div>
        </div>
        <v-btn icon size="small" variant="text"
               :title="t(seasonSeen(s) ? 'play.markUnseen' : 'play.markSeen')"
               :loading="seasonBusyKey === s.ratingKey" @click.stop="toggleSeason(s)">
          <v-icon :color="seasonSeen(s) ? 'success' : 'grey'" size="18">
            {{ seasonSeen(s) ? 'mdi-eye' : 'mdi-eye-off-outline' }}
          </v-icon>
        </v-btn>
        <v-icon size="16">mdi-chevron-right</v-icon>
      </div>

      <!-- series relacionadas -->
      <template v-if="recs.length">
        <div class="section-head">{{ t('series.related') }}</div>
        <div class="section-sub">{{ t('series.relatedFrom') }}</div>
        <div class="rec-grid">
          <div v-for="r in recs" :key="r.tmdb_id" class="rec-card" @click="openRelated(r)">
            <div class="rec-img" :class="{ owned: inLib[`tv:${r.tmdb_id}`] }">
              <img :src="r.poster" loading="lazy" :alt="r.title" />
              <!-- un golpe de ojo: lo que ya tienes se ve sin entrar -->
              <div v-if="inLib[`tv:${r.tmdb_id}`]" class="rec-owned">
                <v-icon size="13">mdi-check-circle</v-icon>
                {{ t('series.inLibrary') }}
              </div>
            </div>
            <div class="rec-title text-truncate">{{ r.title }}</div>
            <div class="rec-year">{{ r.year || '' }}</div>
          </div>
        </div>
      </template>

      <!-- de dónde viene cada dato -->
      <div class="section-head">{{ t('series.providerDetails') }}</div>
      <div class="provider-list">
        <div v-for="(p, i) in providerRows" :key="i" class="provider-row">
          <v-icon size="22" class="provider-icon">{{ p.icon }}</v-icon>
          <div class="provider-main">
            <div class="provider-title">
              {{ p.title }}
              <v-chip v-if="p.badge" size="x-small" variant="outlined" class="ms-2">
                {{ p.badge }}
              </v-chip>
            </div>
            <a v-if="p.link" :href="p.uri" target="_blank" rel="noopener"
               class="provider-uri">{{ p.uri }}</a>
            <div v-else class="provider-uri">{{ p.uri }}</div>
          </div>
        </div>
      </div>
    </template>

    <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.empty') }}
    </div>

    <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
  </div>
</template>

<style scoped>
.hero {
  position: relative;
  border-radius: 12px;
  overflow: hidden;
  background: #232323;
  min-height: 280px;
}
.hero-bg {
  position: absolute; inset: 0;
  background-size: cover; background-position: center 20%;
}
.hero-fade {
  position: absolute; inset: 0;
  background: linear-gradient(180deg, rgba(24, 24, 24, 0.35) 0%,
    rgba(24, 24, 24, 0.82) 70%, #181818 100%);
}
.hero-body {
  position: relative;
  display: flex; gap: 26px; align-items: flex-end;
  padding: 28px;
}
.hero-poster {
  flex: none; width: 170px; aspect-ratio: 2 / 3;
  border-radius: 10px; overflow: hidden; background: #181818;
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
}
.hero-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.hero-info { min-width: 0; padding-bottom: 4px; }
.hero-title { font-size: 2rem; font-weight: 700; line-height: 1.15; }
.hero-meta { margin-top: 6px; font-size: 13px; color: #c9c9c9; }
.hero-actions { display: flex; align-items: center; gap: 8px; margin-top: 16px; }
.hero-summary { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9; max-width: 760px; }
.genre-chip:hover { background: rgba(3, 169, 244, 0.3); color: #fff; }

.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 2px; }
.section-sub { font-size: 12px; color: #a0a0a0; margin-bottom: 10px; }

.season-row {
  display: flex; align-items: center; gap: 14px;
  padding: 8px; border-radius: 8px; cursor: pointer;
}
.season-row:hover { background: rgba(255, 255, 255, 0.06); }
.season-cover {
  width: 56px; height: 84px; flex: none;
  border-radius: 6px; overflow: hidden; background: #232323;
}
.season-cover img { width: 100%; height: 100%; object-fit: cover; display: block; }
.season-main { flex: 1; min-width: 0; }
.season-title { font-size: 14.5px; }
.season-sub { font-size: 12.5px; color: #a0a0a0; }

.rec-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(150px, 46vw), 1fr));
  gap: 18px 14px;
}
.rec-card { cursor: pointer; min-width: 0; }
.rec-img {
  position: relative;
  aspect-ratio: 2 / 3; border-radius: 8px; overflow: hidden;
  background: #232323; transition: transform 0.15s, box-shadow 0.15s;
}
.rec-img.owned { outline: 2px solid #4caf50; outline-offset: -2px; }
.rec-owned {
  position: absolute; left: 0; right: 0; bottom: 0; z-index: 2;
  display: flex; align-items: center; gap: 4px;
  padding: 3px 6px; font-size: 11px; font-weight: 600; color: #fff;
  background: rgba(46, 125, 50, 0.92);
}
.rec-card:hover .rec-img {
  transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.rec-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.rec-title { margin-top: 8px; font-size: 13.5px; }
.rec-year { font-size: 12px; color: #a0a0a0; }

.provider-list { border-top: 1px solid #2d2d2d; }
.provider-row {
  display: flex; gap: 16px; align-items: flex-start;
  padding: 14px 8px; border-bottom: 1px solid #2d2d2d;
}
.provider-icon { color: #a0a0a0; margin-top: 2px; }
.provider-main { min-width: 0; }
.provider-title { font-size: 14px; }
.provider-uri {
  font-size: 12.5px; color: #a0a0a0; word-break: break-all;
  text-decoration: none;
}
a.provider-uri:hover { color: #03a9f4; }

@media (max-width: 700px) {
  .hero-body { flex-direction: column; align-items: flex-start; gap: 16px; padding: 20px; }
  .hero-poster { width: 130px; }
}

.hero-ratings { display: flex; flex-wrap: wrap; gap: 14px; margin-top: 12px; }
.rating-chip {
  display: inline-flex; align-items: center; gap: 6px;
  background: rgba(0, 0, 0, 0.45); border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 8px; padding: 4px 10px; font-size: 13px;
  color: inherit; text-decoration: none;
}
a.rating-chip:hover { border-color: #03a9f4; color: #fff; }
.rating-chip b { font-size: 14px; }
.rating-sub { color: #a0a0a0; font-size: 11.5px; }
.back-btn {
  position: absolute; top: 14px; left: 14px; z-index: 3;
  width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18);
  transition: background 0.15s;
}
.back-btn:hover { background: rgba(0, 0, 0, 0.8); }
.rt-badge {
  display: inline-flex; align-items: center; gap: 3px; margin-left: 8px;
  font-size: 12px; font-weight: 600; color: #e8e8e8;
  background: rgba(0, 0, 0, 0.35); border-radius: 6px; padding: 1px 6px;
}
</style>
