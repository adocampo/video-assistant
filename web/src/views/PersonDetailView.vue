<script setup>
// Full-screen card of a person (route /person/:tmdbId): the door every cast
// face opens. TMDB's photo, name, birth and biography in the user's
// language, and the filmography — ordered by year, newest first — in one of
// two looks the user picks from the header and carries across visits: rows
// (poster, title, year, role) or a grid of big posters. Either way each
// title is marked against the libraries: green in your library (with its
// source badge), purple half-downloaded, orange waiting for the next season,
// red canceled; what can't be computed wears nothing. A title you have jumps
// to its local card; the rest open the TMDB one, with its Seerr button.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarTitle, toolbarIcon } from '../lib/toolbar'
import { prefs, saveUserPrefs } from '../lib/prefs'
import { normalizeView, STATE, SOURCE } from '../lib/personview'
import SourceIcon from '../components/SourceIcon.vue'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()

const tmdbId = computed(() => Number(route.params.tmdbId))
const d = ref(null)
const loading = ref(true)
const failed = ref(false)

// the filmography's look, remembered per user (KV prefs): rows or a grid of
// big posters. The shell's loadUserPrefs may still be in flight when this
// card mounts, so a late answer rides the pref into the view.
const view = ref(normalizeView(prefs.value.personView))
watch(() => prefs.value.personView, (v) => { view.value = normalizeView(v) })
function setView(v) {
  if (v && v !== 'list' && v !== 'grid') return
  if (v) saveUserPrefs({ personView: v })
}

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
        <div class="view-toggle">
          <v-btn-toggle v-model="view" mandatory divided density="compact"
                        color="primary"
                        @update:model-value="setView">
            <v-btn size="small" icon="mdi-view-list" value="list"
                   :title="t('person.viewList')" />
            <v-btn size="small" icon="mdi-view-grid-outline" value="grid"
                   :title="t('person.viewGrid')" />
          </v-btn-toggle>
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

        <!-- the rows: poster, title, year, role, and the marks at the end -->
        <template v-if="view === 'list'">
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

        <!-- the grid: big posters like the Discover rows, the state riding
             as a frame and a corner badge, the source badge when it applies,
             title and year underneath -->
        <div v-else class="film-grid">
          <div v-for="f in d.filmography" :key="f.kind + ':' + f.tmdb_id"
               class="grid-card" @click="go(f)">
            <div class="grid-poster"
                 :style="STATE[f.state] ? { boxShadow: `0 0 0 2px ${STATE[f.state].color}` } : null">
              <img v-if="f.poster" :src="f.poster" loading="lazy" :alt="f.title" />
              <div v-else class="poster-fallback">
                <v-icon size="30">{{ f.kind === 'movie' ? 'mdi-filmstrip' : 'mdi-television-classic' }}</v-icon>
              </div>
              <div v-if="SOURCE[f.source]" class="grid-src">
                <SourceIcon :source="SOURCE[f.source]" :size="15" />
              </div>
              <div v-if="STATE[f.state]" class="grid-state"
                   :style="{ background: STATE[f.state].color }"
                   :title="t('person.state.' + f.state)">
                <v-icon size="13" color="white">{{ STATE[f.state].icon }}</v-icon>
              </div>
            </div>
            <div class="grid-title text-truncate" :title="f.title">{{ f.title }}</div>
            <div class="grid-year">{{ f.year || '' }}</div>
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
.view-toggle { position: absolute; top: 14px; right: 14px; z-index: 3; }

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

.film-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 20px 16px;
}
.grid-card { cursor: pointer; min-width: 0; }
.grid-poster {
  position: relative;
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  transition: transform .15s;
}
.grid-card:hover .grid-poster { transform: translateY(-2px); }
.grid-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.grid-src {
  position: absolute; top: 6px; left: 6px; z-index: 2;
  width: 24px; height: 24px; border-radius: 6px;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.65); overflow: hidden;
}
.grid-state {
  position: absolute; top: 6px; right: 6px; z-index: 2;
  width: 22px; height: 22px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  box-shadow: 0 1px 4px rgba(0, 0, 0, 0.5);
}
.grid-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.grid-year { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }

@media (max-width: 700px) {
  .hero-body { flex-direction: column; align-items: flex-start; gap: 16px; padding: 20px; }
  .hero-photo { width: 120px; }
}
</style>
