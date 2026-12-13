<script setup>
// Full-screen card for a guide program (Dispatcharr or plugin channel): the
// same DetailShell template as movies/series/plugins, fed with the EPG and
// finished with /api/tv/match. When TMDB doesn't recognize the program — or
// the endpoint isn't there yet, the backend deploys separately — the card
// shows with the EPG data alone: title, channel, time slot and progress.
// Playing a guide program means playing its channel on the chosen screen.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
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

// TMDB fills what it matched; the EPG covers the rest
const m = computed(() => match.value)
const title = computed(() => m.value?.title || props.program.title)
const poster = computed(() => m.value?.poster || '')
const metaLine = computed(() => [
  m.value?.year,
  m.value?.rating ? `★ ${Number(m.value.rating).toFixed(1)}` : '',
  m.value?.votes ? t('tmdbd.votesN', { n: m.value.votes }) : '',
  props.channel.source,
].filter(Boolean).join(' · '))
const summary = computed(() => m.value?.synopsis || props.program.description || '')
const genres = computed(() => (m.value?.genres?.length ? m.value.genres
  : props.program.genres) || [])
const cast = computed(() => m.value?.cast || [])
const ep = computed(() => {
  const e = m.value?.episode
  if (e)
    return {
      line: e.title
        ? t('tv.episodeLine', { s: e.season, e: e.episode, title: e.title })
        : t('tv.episodeTE', { s: e.season, e: e.episode }),
      synopsis: e.synopsis || '',
    }
  // no TMDB episode, but the EPG itself carried season/episode
  const p = props.program
  if (p.season && p.episode)
    return { line: t('tv.episodeTE', { s: p.season, e: p.episode }), synopsis: '' }
  return null
})

async function loadMatch() {
  loading.value = true
  match.value = null
  try {
    const r = await api.get('/api/tv/match', {
      title: props.program.title,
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

onMounted(() => {
  refreshPlayers()
  ticker = setInterval(() => { now.value = Date.now() }, 30000)
})
onUnmounted(() => clearInterval(ticker))
</script>

<template>
  <DetailShell page :loading="loading"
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
    <template #ratings>
      <div v-if="ep" class="ep-line">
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
      </template>
      <span v-if="playMsg" class="play-msg">{{ playMsg }}</span>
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
</style>
