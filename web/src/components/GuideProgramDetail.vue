<script setup>
// Card for a guide program (Dispatcharr or plugin channel): the same
// DetailShell template as movies/series/plugins, fed with the EPG and
// finished with /api/tv/match. Whether it opens full-screen or as a popup
// follows the global movieDetail setting, like every other detail.
// Each source contributes its own metadata: the EPG description rules the
// synopsis (in Dispatcharr it is the episode's), TMDB fills poster, cast,
// rating, genres and the episode title, and only backs up where the EPG is
// silent. When TMDB matches, the card also shows «Next on TV» (future
// airings of the program, /api/tv/upcoming) and «More like this» (TMDB
// recommendations, linking to the global TMDB card).
// Playing a guide program means playing its channel on the chosen screen.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'
import { gsettings } from '../lib/settings'
import { players, playerIcon, refreshPlayers, playPluginItem } from '../lib/players'
import DetailShell from './DetailShell.vue'
import ChannelPlayButton from './ChannelPlayButton.vue'

const props = defineProps({
  // {title, start, end, sub_title?, description?, genres?, season?, episode?}
  // with start/end in epoch ms
  program: { type: Object, required: true },
  // {name, number, logo, source, kind}
  channel: { type: Object, required: true },
  // {kind:'darr', srcId, channelId} | {kind:'plugin', provider, item}
  play: { type: Object, required: true },
})
const emit = defineEmits(['close'])
const { t, locale } = useI18n()
const router = useRouter()

// global setting: 'page' (default) → full screen, 'popup' → dialog
const asPage = computed(() => gsettings.value.movieDetail !== 'popup')

const match = ref(null)
const loading = ref(true)
const now = ref(Date.now())
let ticker = null

const hm = (ms) => (Number.isFinite(ms)
  ? new Date(ms).toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit' })
  : '')
const sameDay = (ms) => new Date(ms).toDateString() === new Date(now.value).toDateString()
const when = computed(() => {
  const p = props.program
  if (!Number.isFinite(p.start) || !Number.isFinite(p.end)) return ''
  const time = `${hm(p.start)} – ${hm(p.end)}`
  return sameDay(p.start) ? time
    : `${new Date(p.start).toLocaleDateString(locale.value,
        { weekday: 'short', day: 'numeric', month: 'short' })} · ${time}`
})
const live = computed(() => {
  const p = props.program
  return Number.isFinite(p.start) && Number.isFinite(p.end)
    && p.start <= now.value && now.value < p.end
})
const progress = computed(() => {
  const p = props.program
  if (!live.value || p.end <= p.start) return 0
  return Math.min(100, Math.max(0, ((now.value - p.start) / (p.end - p.start)) * 100))
})

// TMDB fills what it matched (poster, cast, rating, genres); the EPG covers
// the rest
const m = computed(() => match.value)
// the plugin's catalog/guide title wins over the live EPG's own when the EPG
// truncated it («LA PELICULA DE LA SEMANA INDIANA JONES Y…»)
const title = computed(() => m.value?.title || props.program.titulo_completo
  || props.program.title)
const poster = computed(() => m.value?.poster || '')
const metaLine = computed(() => [
  m.value?.year,
  m.value?.rating ? `★ ${Number(m.value.rating).toFixed(1)}` : '',
  m.value?.votes ? t('tmdbd.votesN', { n: m.value.votes }) : '',
  props.channel.source,
].filter(Boolean).join(' · '))
// the source's own synopsis rules: the EPG description is the episode's in
// Dispatcharr (and whatever the plugin brings); TMDB's show overview is the
// fallback for when the EPG says nothing
const summary = computed(() => props.program.description || m.value?.synopsis || '')
const genres = computed(() => (m.value?.genres?.length ? m.value.genres
  : props.program.genres) || [])
const cast = computed(() => m.value?.cast || [])
const ep = computed(() => {
  const e = m.value?.episode
  if (e) {
    // the episode title comes from TMDB; the EPG's sub_title is the fallback
    const title = e.title || props.program.sub_title || ''
    return {
      line: title
        ? t('tv.episodeLine', { s: e.season, e: e.episode, title })
        : t('tv.episodeTE', { s: e.season, e: e.episode }),
      // the EPG episode synopsis already rules the summary: the TMDB episode
      // one only adds something when the summary fell back to the show's
      synopsis: props.program.description ? '' : (e.synopsis || ''),
    }
  }
  // no TMDB episode, but the EPG itself carried season/episode
  const p = props.program
  if (p.season && p.episode)
    return {
      line: p.sub_title
        ? t('tv.episodeLine', { s: p.season, e: p.episode, title: p.sub_title })
        : t('tv.episodeTE', { s: p.season, e: p.episode }),
      synopsis: '',
    }
  return null
})

async function loadMatch() {
  loading.value = true
  match.value = null
  try {
    const r = await api.get('/api/tv/match', {
      title: props.program.titulo_completo || props.program.title,
      year: props.program.year || '',
      date: Number.isFinite(props.program.start)
        ? new Date(props.program.start).toISOString() : '',
      lang: locale.value,
    })
    match.value = r && r.matched ? r : null
  } catch { match.value = null }   // old backend or TMDB down: EPG-only card
  finally { loading.value = false }
}
watch(() => [props.program.title, props.program.start, locale.value],
      loadMatch, { immediate: true })

// «More like this»: TMDB recommendations of the matched card, the same row
// the global TMDB detail paints; each poster opens that global card
const recs = ref([])
async function loadRecs() {
  recs.value = []
  const mm = match.value
  if (!mm) return
  try {
    recs.value = await api.get(`/api/tmdb/${mm.type}/${mm.tmdb_id}/recommendations`,
                               { lang: locale.value }) || []
  } catch { recs.value = [] }
}
watch(match, loadRecs)

// «Next on TV»: future airings of this same program. A plugin channel may
// carry its source's own guide (program.upcoming: the rest of the evening on
// this channel); otherwise the future Dispatcharr airings of the title,
// whether or not TMDB matched — for series the upcoming episodes/parts, for
// movies the reruns on this or other channels
const upcoming = ref([])
async function loadUpcoming() {
  upcoming.value = []
  const own = props.program.upcoming
  if (own?.length) {
    upcoming.value = own.map((u) => ({ ...u, name: u.title,
                                       channel: props.channel.name,
                                       logo: props.channel.logo }))
    return
  }
  if (!props.program.title) return
  try {
    const r = await api.get('/api/tv/upcoming',
                            { title: props.program.title, days: 7 })
    upcoming.value = r?.items || []
  } catch { upcoming.value = [] }   // old backend: no section, no error
}
watch(() => [props.program.title, props.program.upcoming, locale.value],
      loadUpcoming, { immediate: true })
const upWhen = (iso) => {
  const d = new Date(iso)
  return `${d.toLocaleDateString(locale.value,
      { weekday: 'short', day: 'numeric', month: 'short' })} · ${hm(d.getTime())}`
}
function openUpcoming(u) {
  if (!u.src_id) return   // the source's own guide: informative rows only
  router.push(`/airing/${u.src_id}/${u.channel_id}`
              + `/${Math.floor(Date.parse(u.start) / 1000)}`)
}

// plugin channels play through the provider's live ref (the pick popup's
// gesture); Dispatcharr reuses ChannelPlayButton's screen menu
const playing = ref(false)
const playMsg = ref('')
async function playOn(p) {
  playing.value = true
  playMsg.value = ''
  try {
    await playPluginItem(props.play.provider, props.play.item, { player: p })
  } catch (e) {
    playMsg.value = e.message || String(e)
  } finally {
    playing.value = false
  }
}

// «watch from the beginning» of a program on air: launch the channel with
// start = now - program start; the relay caps it to its DVR window, so on a
// stream without DVR it simply lands on the live edge
const starting = ref(false)
async function playFromStart(p) {
  starting.value = true
  playMsg.value = ''
  try {
    const ps = props.program.start
    await playPluginItem(props.play.provider, props.play.item, {
      player: p,
      programStart: ps / 1000,
      start: Math.max(0, Math.round((Date.now() - ps) / 1000)),
    })
  } catch (e) {
    playMsg.value = e.message || String(e)
  } finally {
    starting.value = false
  }
}

onMounted(() => {
  refreshPlayers()
  ticker = setInterval(() => { now.value = Date.now() }, 30000)
})
onUnmounted(() => clearInterval(ticker))
</script>

<template>
  <DetailShell :page="asPage" :open="true" :loading="loading"
               :hero-bg="m?.backdrop || channel.thumb || ''" :poster="poster"
               poster-icon="mdi-television-classic"
               :title="title" :meta-line="metaLine"
               :genres="genres" :genre-action="false" :summary="summary"
               :cast="cast" :has-actions="true"
               @close="emit('close')">
    <!-- channel + time slot + progress of the program on air -->
    <template #crumbs>
      <div class="air-line">
        <img v-if="channel.logo" :src="channel.logo" :alt="channel.name" />
        <b>{{ [channel.name,
               channel.number != null ? String(channel.number) : null
        ].filter(Boolean).join(' · ') }}</b>
        <span>{{ when }}</span>
        <span v-if="live" class="air-live">{{ t('tv.live') }}</span>
      </div>
      <div v-if="live" class="air-prog">
        <div :style="{ width: progress + '%' }" />
      </div>
      <div v-if="live" class="air-ends">
        {{ t('tv.endsAt', { time: hm(program.end) }) }}
      </div>
    </template>
    <!-- episode line: inside the hero on the page, inside the dialog body
         when the card is a popup -->
    <template v-if="ep && asPage" #ratings>
      <div class="ep-line">
        <div>{{ ep.line }}</div>
        <p v-if="ep.synopsis" class="ep-syn">{{ ep.synopsis }}</p>
      </div>
    </template>
    <template v-if="ep && !asPage" #extra>
      <div class="ep-line">
        <div>{{ ep.line }}</div>
        <p v-if="ep.synopsis" class="ep-syn">{{ ep.synopsis }}</p>
      </div>
    </template>
    <template #actions>
      <ChannelPlayButton v-if="play.kind === 'darr'" :src-id="play.srcId"
                         :channel-id="play.channelId" :channel-name="channel.name"
                         :subtitle="program.title" :thumb="channel.logo" />
      <template v-else>
        <v-menu :offset="8" location="bottom start">
          <template #activator="{ props: mp }">
            <v-btn v-bind="mp" color="primary" variant="flat"
                   prepend-icon="mdi-play" :loading="playing">
              {{ t('play.playOn') }}
            </v-btn>
          </template>
          <v-list density="compact" min-width="200" class="py-1">
            <v-list-item v-for="p in players" :key="p.id"
                         :prepend-icon="playerIcon(p)" @click="playOn(p)">
              <v-list-item-title>{{ p.name }}</v-list-item-title>
              <v-list-item-subtitle>{{ p.profile }}</v-list-item-subtitle>
            </v-list-item>
            <div v-if="!players.length"
                 class="text-body-2 text-medium-emphasis px-4 py-2">
              {{ t('play.noPlayers') }}
            </div>
          </v-list>
        </v-menu>
        <!-- on air: the DVR window lets us go back to the program's start -->
        <v-menu v-if="live" :offset="8" location="bottom start">
          <template #activator="{ props: mp }">
            <v-btn v-bind="mp" variant="tonal" prepend-icon="mdi-restart"
                   :loading="starting">
              {{ t('play.startFromBeginning') }}
            </v-btn>
          </template>
          <v-list density="compact" min-width="200" class="py-1">
            <v-list-item v-for="p in players" :key="p.id"
                         :prepend-icon="playerIcon(p)" @click="playFromStart(p)">
              <v-list-item-title>{{ p.name }}</v-list-item-title>
              <v-list-item-subtitle>{{ p.profile }}</v-list-item-subtitle>
            </v-list-item>
            <div v-if="!players.length"
                 class="text-body-2 text-medium-emphasis px-4 py-2">
              {{ t('play.noPlayers') }}
            </div>
          </v-list>
        </v-menu>
      </template>
      <span v-if="playMsg" class="play-msg">{{ playMsg }}</span>
    </template>
    <template #body>
      <!-- when they show it again: future airings on any Dispatcharr channel -->
      <template v-if="upcoming.length">
        <div class="section-head">{{ t('tv.nextOnTv') }}</div>
        <div class="up-list">
          <div v-for="(u, i) in upcoming" :key="i" class="up-row"
               :class="{ 'up-plain': !u.src_id }" @click="openUpcoming(u)">
            <div class="up-logo">
              <img v-if="u.logo" :src="u.logo" :alt="u.channel" loading="lazy" />
              <img v-else-if="u.logo_id" :src="`/api/darr/${u.src_id}/logo/${u.logo_id}`"
                   :alt="u.channel" loading="lazy" />
              <v-icon v-else size="20" color="#6d6d6d">mdi-television-classic</v-icon>
            </div>
            <div class="up-main">
              <div class="up-ch">
                <span v-if="u.number != null" class="up-num">{{ u.number }}</span>
                {{ u.name || u.channel }}
              </div>
              <div v-if="u.sub_title" class="up-sub text-truncate">{{ u.sub_title }}</div>
            </div>
            <div class="up-when">{{ upWhen(u.start) }}</div>
            <v-icon v-if="u.src_id" size="16" color="rgba(var(--v-theme-on-surface), 0.4)"
                    flex-none>mdi-chevron-right</v-icon>
          </div>
        </div>
      </template>
      <!-- TMDB matched: the related titles, same row as the global card -->
      <template v-if="recs.length">
        <div class="section-head">{{ t('tmdbd.related') }}</div>
        <div class="rec-grid">
          <div v-for="r in recs" :key="r.tmdb_id" class="rec-card"
               @click="router.push(`/tmdb/${m.type}/${r.tmdb_id}`)">
            <div class="rec-img"><img :src="r.poster" loading="lazy" :alt="r.title" /></div>
            <div class="rec-title text-truncate">{{ r.title }}</div>
            <div class="rec-year">{{ r.year || '' }}</div>
          </div>
        </div>
      </template>
    </template>
  </DetailShell>
</template>

<style scoped>
.air-line {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  font-size: 13px; color: #c9c9c9; margin-bottom: 6px;
}
.air-line b { color: #fff; font-size: 14px; }
.air-line img {
  width: 40px; height: 26px; object-fit: contain; border-radius: 4px;
  background: rgb(var(--v-theme-surface)); padding: 2px;
}
.air-live {
  color: #ff8a80; font-size: 11px;
  text-transform: uppercase; letter-spacing: 0.4px;
}
.air-prog {
  height: 3px; border-radius: 2px; max-width: 420px;
  background: rgba(255, 255, 255, 0.18); overflow: hidden;
}
.air-prog > div { height: 100%; border-radius: 2px; background: rgb(var(--v-theme-primary)); }
.air-ends { font-size: 11.5px; color: rgba(255, 255, 255, 0.55); margin-top: 3px; }
.ep-line { margin-top: 10px; font-size: 14px; color: #90caf9; font-weight: 600; }
.ep-line .ep-syn {
  margin-top: 4px; font-size: 13px; font-weight: 400; color: #c9c9c9;
  max-width: 760px;
}
.play-msg { color: #8fd19e; font-size: 13px; }

.section-head { font-size: 1.1rem; font-weight: 600; margin: 28px 0 10px; }

/* «Next on TV»: one row per future airing (channel, episode/part, when) */
.up-list { display: flex; flex-direction: column; }
.up-row {
  display: flex; align-items: center; gap: 12px;
  padding: 6px 4px; border-radius: 8px; cursor: pointer;
}
.up-row:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.up-plain { cursor: default; }
.up-logo {
  width: 44px; height: 30px; flex: none; border-radius: 4px;
  background: rgb(var(--v-theme-surface));
  display: flex; align-items: center; justify-content: center;
}
.up-logo img { width: 100%; height: 100%; object-fit: contain; display: block; }
.up-main { flex: 1; min-width: 0; }
.up-ch { font-size: 13px; }
.up-num { font-size: 11px; color: rgba(var(--v-theme-on-surface), 0.5); margin-right: 6px; }
.up-sub { font-size: 11.5px; color: rgba(var(--v-theme-on-surface), 0.55); }
.up-when { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.7); flex: none; }

/* «More like this»: the same poster row as the global TMDB detail */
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
.rec-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.rec-title { margin-top: 8px; font-size: 13.5px; }
.rec-year { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
</style>
