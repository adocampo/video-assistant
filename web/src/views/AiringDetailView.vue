<script setup>
// Full-screen detail page for a single guide airing (route /airing/…).
// Fetches the program from the backend and, if TMDB recognizes it, delegates
// to the usual TMDB detail view (ratings, synopsis, seasons, related titles)
// with the channel banner on top. Programs TMDB doesn't know (news,
// magazines, sports…) are shown with what the EPG itself says.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarTitle, toolbarIcon, crumbs } from '../lib/toolbar'
import ChannelPlayButton from '../components/ChannelPlayButton.vue'
import TmdbDetailView from './TmdbDetailView.vue'

const route = useRoute()
const router = useRouter()
const { t, locale } = useI18n()

const srcId = computed(() => route.params.srcId)
const channelId = computed(() => Number(route.params.channelId))
const start = computed(() => Number(route.params.start))
const guideTo = computed(() => `/browse/darr/${srcId.value}/guide`)

const data = ref(null)
const loading = ref(true)
const failed = ref(false)
// what this view set in the toolbar: I only clear what is still mine
let myTitle = ''
let myIcon = ''
let myCrumbs = []
let disposed = false
// live clock: the play button only shows while the airing is live; otherwise a countdown
const nowT = ref(Date.now())
let tickT = null

const airLive = computed(() => {
  const a = data.value?.program
  if (!a) return false
  const n = nowT.value
  return new Date(a.start).getTime() <= n && n < new Date(a.end).getTime()
})
const airStartsIn = computed(() => {
  const a = data.value?.program
  if (!a) return ''
  const mins = Math.round((new Date(a.start).getTime() - nowT.value) / 60000)
  if (mins <= 0 || mins >= 24 * 60) return ''
  return mins < 60
    ? t('airing.inMin', { n: mins })
    : t('airing.inHour', { h: Math.floor(mins / 60), m: mins % 60 })
})

const airLogo = computed(() => (data.value?.program?.logo_id
  ? `/api/darr/${srcId.value}/logo/${data.value.program.logo_id}` : ''))
const hm = (iso) => (iso ? new Date(iso).toLocaleTimeString(locale.value,
  { hour: '2-digit', minute: '2-digit' }) : '')
const airWhen = computed(() => {
  const a = data.value?.program
  if (!a) return ''
  const d = new Date(a.start).toLocaleDateString(locale.value,
    { weekday: 'short', day: 'numeric', month: 'short' })
  return `${d} · ${hm(a.start)} – ${hm(a.end)}`
})
const airTE = computed(() => {
  const a = data.value?.program
  if (!a) return ''
  if (a.season && a.episode) return `T${a.season} · E${a.episode}`
  return a.season ? `T${a.season}` : (a.episode ? `E${a.episode}` : '')
})

async function load() {
  loading.value = true
  failed.value = false
  data.value = null
  try {
    data.value = await api.get(`/api/darr/${srcId.value}/epg/program`,
      { channel_id: channelId.value, start: start.value, lang: locale.value })
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
  // the child TMDB detail view paints its own toolbar; the fallback goes through here
  // (with an ownership guard: Vue's unmounted runs after the incoming view's
  // setup and must not tear down whatever it has set)
  if (disposed || !data.value || data.value.match) return
  myTitle = toolbarTitle.value = t('guide.title')
  myIcon = toolbarIcon.value = 'tv-minimal'
  myCrumbs = [{ title: t('guide.title'), to: guideTo.value },
              { title: data.value.program.title }]
  crumbs.value = myCrumbs
}
onMounted(() => {
  load()
  tickT = setInterval(() => { nowT.value = Date.now() }, 30000)
})
onUnmounted(() => clearInterval(tickT))
watch([srcId, channelId, start], load)
watch(locale, load)
onUnmounted(() => {
  disposed = true
  // the identity check is enough: if the child TMDB detail view (or the
  // incoming view) already owns the toolbar, my my* values won't match and I don't clear
  if (toolbarTitle.value === myTitle) toolbarTitle.value = ''
  if (toolbarIcon.value === myIcon) toolbarIcon.value = ''
  if (crumbs.value === myCrumbs) crumbs.value = []
})
function goBack() {
  if (window.history.state?.back) router.back()
  else router.push(guideTo.value)
}
</script>

<template>
  <v-progress-linear v-if="loading" indeterminate color="primary" />

  <TmdbDetailView v-else-if="data?.match" :kind="data.match.kind"
                  :tmdb-id="data.match.tmdb_id" :airing="data.program"
                  :episode="data.episode" />

  <!-- what TMDB doesn't know: the detail page exactly as the EPG describes it,
       with the same layout as the movie hero (poster on the left: without TMDB,
       the channel logo is all there is) -->
  <template v-else-if="data">
    <div class="hero">
      <div class="hero-fade" />
      <div class="back-btn" :title="t('tmdbd.back')" @click="goBack">
        <v-icon size="22">mdi-arrow-left</v-icon>
      </div>
      <div class="air-bar">
        <div class="air-when">
          <b class="air-ch-name">
            {{ [data.program.channel,
                data.program.number != null ? String(data.program.number) : null
            ].filter(Boolean).join(' · ') }}
          </b>
          <span>{{ airWhen }}</span>
          <span v-if="airTE" class="air-te">{{ airTE }}</span>
          <span v-if="airLive" class="air-live">{{ t('tv.live') }}</span>
        </div>
        <v-spacer />
        <ChannelPlayButton v-if="airLive" :src-id="srcId" :channel-id="channelId"
                           :channel-name="data.program.channel"
                           :subtitle="data.program.title" :thumb="airLogo" />
        <span v-else-if="airStartsIn" class="air-soon" :title="airWhen">
          <v-icon size="14" class="me-1">mdi-clock-outline</v-icon>
          {{ airStartsIn }}
        </span>
      </div>
      <div class="hero-body">
        <div class="hero-poster">
          <img v-if="airLogo" :src="airLogo" :alt="data.program.channel" />
          <div v-else class="poster-fallback"><v-icon size="40">mdi-television-classic</v-icon></div>
        </div>
        <div class="hero-info">
          <h1 class="hero-title">{{ data.program.title }}</h1>
          <div v-if="data.program.sub_title" class="hero-ep">
            {{ data.program.sub_title }}
          </div>
          <div v-if="data.program.genres?.length || data.program.country"
               class="d-flex flex-wrap ga-1 mt-3">
            <v-chip v-for="g in data.program.genres" :key="g" size="small"
                    variant="tonal">{{ g }}</v-chip>
            <v-chip v-if="data.program.country" size="small" variant="text"
                    class="text-medium-emphasis">{{ data.program.country }}</v-chip>
          </div>
          <p v-if="data.program.description" class="hero-summary">
            {{ data.program.description }}
          </p>
        </div>
      </div>
    </div>
  </template>

  <div v-else-if="failed" class="text-body-2 text-medium-emphasis mt-8 text-center">
    {{ t('airing.notFound') }}
    <div class="mt-3">
      <v-btn size="small" variant="tonal" color="primary" @click="load">
        {{ t('tmdbd.retry') }}
      </v-btn>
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
.hero-fade {
  position: absolute; inset: 0;
  background: linear-gradient(115deg, rgba(38, 38, 46, 0.9) 0%,
    rgba(24, 24, 24, 0.7) 55%, #181818 100%);
}
.back-btn {
  position: absolute; top: 14px; left: 14px; z-index: 3;
  width: 38px; height: 38px; border-radius: 50%;
  display: flex; align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.55); color: #fff; cursor: pointer;
  border: 1px solid rgba(255, 255, 255, 0.18);
  transition: background 0.15s;
}
.back-btn:hover { background: rgba(0, 0, 0, 0.8); }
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
.hero-body { position: relative; display: flex; gap: 26px; align-items: flex-end; padding: 28px; }
.hero-poster {
  flex: none; width: 170px; aspect-ratio: 2 / 3;
  border-radius: 10px; overflow: hidden; background: rgb(var(--v-theme-background));
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.55);
  display: flex; align-items: center; justify-content: center;
}
.hero-poster img { width: 100%; height: 100%; object-fit: contain; display: block; padding: 12px; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center; color: #4d4d4d;
}
.hero-info { min-width: 0; padding-bottom: 4px; }
.hero-title { font-size: 2rem; font-weight: 700; line-height: 1.15; }
.hero-ep { margin-top: 6px; font-size: 14.5px; color: #e8e8e8; }
.hero-summary {
  margin-top: 14px; font-size: 13.5px; line-height: 1.5;
  color: #c9c9c9; max-width: 760px; white-space: pre-line;
}

@media (max-width: 700px) {
  .air-bar { padding: 14px 20px 0 60px; flex-wrap: wrap; }
  .hero-body { flex-direction: column; align-items: flex-start; gap: 16px; padding: 20px; }
  .hero-poster { width: 130px; }
}
</style>
