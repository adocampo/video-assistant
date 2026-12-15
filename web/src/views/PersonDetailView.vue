<script setup>
// Full-screen card of a person (route /person/:tmdbId): the door every cast
// face opens. TMDB's photo, name, birth and biography in the user's
// language, and the filmography as rows — poster, title, year, role — each
// one marked against the libraries: green in your library (with its source
// badge), purple half-downloaded, orange waiting for the next season, red
// canceled; what can't be computed wears nothing. A title you have jumps to
// its local card; the rest open the TMDB one, with its Seerr button.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarTitle, toolbarIcon } from '../lib/toolbar'
import SourceIcon from '../components/SourceIcon.vue'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()

const tmdbId = computed(() => Number(route.params.tmdbId))
const d = ref(null)
const loading = ref(true)
const failed = ref(false)

// the four state words the server paints (and the honest green of "it's
// there"); anything else — null included — wears no mark
const STATE = {
  have: { icon: 'mdi-check-circle', color: '#4caf50' },
  partial: { icon: 'mdi-download', color: '#7c4dff' },
  waiting: { icon: 'mdi-hourglass-top', color: '#ff9800' },
  canceled: { icon: 'mdi-close-octagon', color: '#ef5350' },
}
const SOURCE = { plex: 'plex', vod: 'dispatcharr', local: 'local' }

// a TMDB date at the precision it has (birthdays are full dates or nothing,
// but TMDB has been seen leaving the day at 00)
function fmtDate(iso) {
  if (!iso) return ''
  const [y, m, dd] = String(iso).split('-').map(Number)
  if (!y) return ''
  if (!m) return String(y)
  const dt = new Date(y, m - 1, dd || 1)
  return dt.toLocaleDateString(locale.value,
    dd ? { day: 'numeric', month: 'long', year: 'numeric' }
       : { month: 'long', year: 'numeric' })
}
const born = computed(() => {
  const x = d.value
  if (!x?.birthday) return ''
  const date = fmtDate(x.birthday)
  return x.birthplace
    ? t('person.bornPlace', { date, place: x.birthplace })
    : t('person.born', { date })
})
const died = computed(() => (d.value?.deathday
  ? t('person.died', { date: fmtDate(d.value.deathday) }) : ''))

// what a row's click opens: the local card when the libraries have it,
// the TMDB card (with its Seerr button) when they don't
function go(f) {
  if (f.in_library && f.library_id != null && f.rating_key)
    router.push(f.kind === 'movie'
      ? `/movie/${f.library_id}/${f.rating_key}`
      : `/series/${f.library_id}/${f.rating_key}`)
  else router.push(`/tmdb/${f.kind}/${f.tmdb_id}`)
}

// the toolbar says who we're looking at (same late-cleanup dance as the
// title detail: the old view unmounts after the new one has spoken)
let myTitle = ''
let myIcon = ''
let disposed = false
async function load() {
  loading.value = true
  failed.value = false
  d.value = null
  try {
    const det = await api.get(`/api/person/${tmdbId.value}`, { lang: locale.value })
    if (!det) throw new Error('empty detail')
    if (disposed) return
    d.value = det
    myTitle = toolbarTitle.value = det.name || t('person.title')
    myIcon = toolbarIcon.value = 'mdi-account-circle-outline'
  } catch {
    if (!disposed) failed.value = true
  } finally {
    if (!disposed) loading.value = false
  }
}
onMounted(load)
watch(tmdbId, load)
onUnmounted(() => {
  disposed = true
  if (toolbarTitle.value === myTitle) toolbarTitle.value = ''
  if (toolbarIcon.value === myIcon) toolbarIcon.value = ''
})
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <template v-if="d">
      <div class="hero">
        <div class="back-btn" :title="t('tmdbd.back')" @click="router.back()">
          <v-icon size="22">mdi-arrow-left</v-icon>
        </div>
        <div class="hero-body">
          <div class="hero-photo">
            <img v-if="d.profile" :src="d.profile" :alt="d.name" />
            <div v-else class="poster-fallback"><v-icon size="40">mdi-account</v-icon></div>
          </div>
          <div class="hero-info">
            <h1 class="hero-title">{{ d.name }}</h1>
            <div v-if="born || died" class="hero-meta">
              <span v-if="born">{{ born }}</span>
              <span v-if="died" class="hero-died"> · {{ died }}</span>
            </div>
            <p v-if="d.bio" class="hero-bio">{{ d.bio }}</p>
          </div>
        </div>
      </div>

      <template v-if="d.filmography?.length">
        <div class="section-head">{{ t('person.filmography') }}</div>
        <div v-for="f in d.filmography" :key="f.kind + ':' + f.tmdb_id"
             class="film-row" @click="go(f)">
          <div class="film-poster">
            <img v-if="f.poster" :src="f.poster" loading="lazy" :alt="f.title" />
            <div v-else class="poster-fallback">
              <v-icon size="22">{{ f.kind === 'movie' ? 'mdi-filmstrip' : 'mdi-television-classic' }}</v-icon>
            </div>
          </div>
          <div class="film-main">
            <div class="film-title">
              <v-icon size="14" class="film-kind">
                {{ f.kind === 'movie' ? 'mdi-cinema' : 'mdi-television-classic' }}
              </v-icon>
              {{ f.title }}
              <span v-if="f.year" class="film-year">{{ f.year }}</span>
            </div>
            <div v-if="f.role" class="film-role text-truncate">{{ f.role }}</div>
          </div>
          <div v-if="f.in_library" class="film-marks" :title="f.state ? t('person.state.' + f.state) : ''">
            <SourceIcon v-if="SOURCE[f.source]" :source="SOURCE[f.source]" :size="15" />
            <v-icon v-if="STATE[f.state]" :color="STATE[f.state].color" size="18">
              {{ STATE[f.state].icon }}
            </v-icon>
          </div>
          <v-icon v-else size="16" class="film-open">mdi-open-in-new</v-icon>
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
  min-height: 220px;
}
.hero-body { position: relative; display: flex; gap: 26px; align-items: flex-end; padding: 28px; }
.hero-photo {
  flex: none; width: 160px; aspect-ratio: 2 / 3;
  border-radius: 10px; overflow: hidden; background: rgb(var(--v-theme-background));
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
}
.hero-photo img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center; color: #4d4d4d;
}
.hero-info { min-width: 0; padding-bottom: 4px; }
.hero-title { font-size: 2rem; font-weight: 700; line-height: 1.15; }
.hero-meta { margin-top: 6px; font-size: 13px; color: #c9c9c9; }
.hero-died { color: #9e9e9e; }
.hero-bio { margin-top: 14px; font-size: 13.5px; line-height: 1.5; color: #c9c9c9; max-width: 760px; white-space: pre-line; }
.back-btn {
  position: absolute; top: 14px; left: 14px; z-index: 3;
  width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18);
  transition: background 0.15s;
}
.back-btn:hover { background: rgba(0, 0, 0, 0.8); }

.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 10px; }
.film-row {
  display: flex; align-items: center; gap: 14px;
  padding: 8px; border-radius: 8px; cursor: pointer;
}
.film-row:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.film-poster {
  width: 56px; height: 84px; flex: none; border-radius: 6px;
  overflow: hidden; background: rgb(var(--v-theme-surface));
}
.film-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.film-main { flex: 1; min-width: 0; }
.film-title { font-size: 14.5px; }
.film-kind { color: #8f8f8f; margin-right: 4px; }
.film-year { color: rgba(var(--v-theme-on-surface), 0.62); font-size: 12.5px; margin-left: 6px; }
.film-role { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); margin-top: 2px; }
.film-marks { display: flex; align-items: center; gap: 8px; flex: none; }
.film-open { color: rgba(var(--v-theme-on-surface), 0.35); flex: none; }

@media (max-width: 700px) {
  .hero-body { flex-direction: column; align-items: flex-start; gap: 16px; padding: 20px; }
  .hero-photo { width: 120px; }
}
</style>
