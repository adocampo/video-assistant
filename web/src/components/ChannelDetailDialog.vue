<script setup>
import { ref, computed, watch, onUnmounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { players, refreshPlayers, playOn, playerIcon, groupInfo, playCtx, defaultPlayer } from '../lib/players'

// Ficha de un canal de TV: logo, lo que se está emitiendo (con progreso
// hasta el final) y la programación que viene, todo del EPG de Dispatcharr.
// La reproducción elige pantalla aquí, como en la ficha de ficheros.
const props = defineProps({
  open: Boolean,
  srcId: [String, Number],
  channel: Object, // { id, name, number, group, logo_id }
})
const emit = defineEmits(['update:open'])

const { t, locale } = useI18n()
const loading = ref(false)
const progs = ref([])
const brokenLogo = ref(false)
const playing = ref(false)
const playMsg = ref('')
const now = ref(Date.now())
let ticker = null

const logoUrl = computed(() => (props.channel?.logo_id && !brokenLogo.value)
  ? `/api/darr/${props.srcId}/logo/${props.channel.logo_id}` : '')
const hm = (iso) => (iso ? new Date(iso).toLocaleTimeString(locale.value,
  { hour: '2-digit', minute: '2-digit' }) : '')

const cur = computed(() => progs.value.find((p) =>
  new Date(p.start).getTime() <= now.value && now.value < new Date(p.end).getTime())
  || null)
const upcoming = computed(() => progs.value.filter((p) =>
  new Date(p.start).getTime() > now.value).slice(0, 12))
const progress = computed(() => {
  const c = cur.value
  if (!c) return 0
  const s = new Date(c.start).getTime(), e = new Date(c.end).getTime()
  return e > s ? Math.min(100, Math.max(0, (now.value - s) * 100 / (e - s))) : 0
})

watch(() => [props.open, props.channel], async ([on, ch]) => {
  progs.value = []
  playMsg.value = ''
  brokenLogo.value = false
  clearInterval(ticker)
  ticker = null
  if (!on || !ch) return
  loading.value = true
  now.value = Date.now()
  ticker = setInterval(() => { now.value = Date.now() }, 30000)
  try {
    const r = await api.get(`/api/darr/${props.srcId}/epg/${ch.id}`)
    progs.value = r.programs || []
  } catch { progs.value = [] } finally { loading.value = false }
}, { immediate: true })
onUnmounted(() => clearInterval(ticker))

// mismo reparto que la lista: con grupo elegido, el botón principal va al
// primario (+N); si no, a elegir pantalla
const groupTarget = computed(() => {
  const { primary } = groupInfo()
  if (!primary) return null
  if (primary.kind === 'group') {
    const n = (primary.members || []).length
    return { primary, label: n > 1 ? `${primary.name} +${n - 1}` : primary.name }
  }
  const extra = (playCtx.group || []).length
  return extra ? { primary, label: `${primary.name} +${extra}` } : null
})
const mainPlayer = computed(() =>
  players.value.find((x) => x.id === playCtx.playerId) || defaultPlayer())

async function playOnPlayer(p) {
  playing.value = true
  playMsg.value = ''
  try {
    const r = await playOn(p.id,
      { kind: 'darr', src_id: props.srcId, channel_id: props.channel.id },
      '', '', { title: props.channel.name, subtitle: cur.value?.title || '',
                thumb: logoUrl.value })
    emit('update:open', false)
    window.dispatchEvent(new CustomEvent('va:toast', {
      detail: t('play.started', { title: r.title, player: r.player }),
    }))
  } catch (e) {
    playMsg.value = e.message || String(e)
  } finally {
    playing.value = false
  }
}

function close() { emit('update:open', false) }
refreshPlayers()
</script>

<template>
  <v-dialog :model-value="open" max-width="640" class="va-dialog-fluid"
            @update:model-value="close">
    <v-card variant="flat" color="grey-darken-4" class="ch-card">
      <div class="ch-head">
        <v-spacer />
        <v-btn icon variant="text" size="small" :title="t('detail.close')"
               @click="close">
          <v-icon>mdi-close</v-icon>
        </v-btn>
      </div>

      <v-progress-linear v-if="loading" indeterminate color="primary" />

      <div v-if="channel" class="ch-body">
        <div class="ch-id">
          <div class="ch-logo">
            <img v-if="logoUrl" :src="logoUrl" :alt="channel.name"
                 @error="brokenLogo = true" />
            <v-icon v-else size="40" color="#6d6d6d">mdi-television-classic</v-icon>
          </div>
          <div class="ch-names">
            <div class="text-h6 ch-title">{{ channel.name }}</div>
            <div class="text-body-2 text-medium-emphasis">
              {{ [channel.number != null ? String(channel.number) : null,
                  channel.group].filter(Boolean).join(' · ') }}
            </div>
          </div>
        </div>

        <div v-if="cur" class="ch-now">
          <div class="ch-label">
            <span class="ch-tag">{{ t('tv.now') }}</span>
            <span class="text-medium-emphasis">{{ hm(cur.start) }} – {{ hm(cur.end) }}</span>
            <span v-if="cur.is_live" class="ch-tag live">{{ t('tv.live') }}</span>
          </div>
          <div class="text-subtitle-1 ch-prog">{{ cur.title }}</div>
          <div v-if="cur.sub_title" class="text-caption text-medium-emphasis">
            {{ cur.sub_title }}
          </div>
          <v-progress-linear :model-value="progress" height="4" rounded
                             color="primary" class="mt-2" />
          <div class="text-caption text-medium-emphasis mt-1">
            {{ t('tv.endsAt', { time: hm(cur.end) }) }}
          </div>
          <p v-if="cur.description" class="text-body-2 ch-desc">{{ cur.description }}</p>
        </div>
        <div v-else-if="!loading" class="text-body-2 text-medium-emphasis ch-now">
          <v-icon size="14" class="mr-1">mdi-information-outline</v-icon>
          {{ t('tv.noEpg') }}
        </div>

        <template v-if="upcoming.length">
          <div class="ch-label mt-4"><span class="ch-tag">{{ t('tv.next') }}</span></div>
          <div class="ch-sched">
            <div v-for="(p, i) in upcoming" :key="i" class="ch-sched-row">
              <span class="ch-time">{{ hm(p.start) }}</span>
              <span class="text-truncate">{{ p.title }}</span>
            </div>
          </div>
        </template>

        <div class="play-bar mt-4">
          <template v-if="players.length">
            <div v-if="groupTarget" class="split-btn">
              <v-btn color="primary" variant="flat" :loading="playing"
                     height="40" class="split-main"
                     @click="playOnPlayer(groupTarget.primary)">
                <v-icon size="18" class="mr-1">mdi-play</v-icon>
                {{ groupTarget.label }}
              </v-btn>
              <v-menu :offset="4" location="bottom end">
                <template #activator="{ props: cprops }">
                  <v-btn v-bind="cprops" color="primary" variant="flat"
                         height="40" class="split-chev" :loading="playing"
                         icon="mdi-chevron-down" />
                </template>
                <v-list density="compact" min-width="200" class="py-1">
                  <v-list-item v-for="p in players" :key="p.id"
                               :prepend-icon="playerIcon(p)"
                               @click="playOnPlayer(p)">
                    <v-list-item-title>{{ p.name }}</v-list-item-title>
                    <v-list-item-subtitle>{{ p.profile }}</v-list-item-subtitle>
                  </v-list-item>
                </v-list>
              </v-menu>
            </div>
            <v-menu v-else :offset="8" location="bottom start">
              <template #activator="{ props: mprops }">
                <v-btn v-bind="mprops" color="primary" variant="flat"
                       prepend-icon="mdi-play" :loading="playing">
                  {{ t('play.playOn') }}
                </v-btn>
              </template>
              <v-list density="compact" min-width="200" class="py-1">
                <v-list-item v-for="p in players" :key="p.id"
                             :prepend-icon="playerIcon(p)"
                             @click="playOnPlayer(p)">
                  <v-list-item-title>{{ p.name }}</v-list-item-title>
                  <v-list-item-subtitle>{{ p.profile }}</v-list-item-subtitle>
                </v-list-item>
              </v-list>
            </v-menu>
          </template>
          <span v-else class="text-caption text-medium-emphasis">
            {{ t('play.noPlayers') }}
          </span>
        </div>
        <div v-if="playMsg" class="text-body-2 play-msg mt-2">{{ playMsg }}</div>
      </div>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.ch-card { border-radius: 12px !important; overflow: hidden; }
.ch-head { display: flex; align-items: center; padding: 8px 12px 0; }
.ch-body { padding: 8px 24px 24px; min-width: 0; }
.ch-id { display: flex; align-items: center; gap: 16px; }
.ch-logo {
  flex: none;
  width: 104px; height: 60px;
  border-radius: 8px;
  background: #181818;
  display: flex; align-items: center; justify-content: center;
  overflow: hidden;
}
.ch-logo img { width: 100%; height: 100%; object-fit: contain; display: block; }
.ch-names { min-width: 0; }
.ch-title { font-weight: 600; line-height: 1.2; }
.ch-now { margin-top: 16px; }
.ch-label { display: flex; align-items: center; gap: 8px; font-size: 12.5px; }
.ch-tag {
  background: rgba(255, 255, 255, 0.1);
  border-radius: 4px;
  padding: 1px 7px;
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.4px;
}
.ch-tag.live { color: #ff8a80; }
.ch-prog { margin-top: 6px; }
.ch-desc {
  margin-top: 10px;
  line-height: 1.5;
  color: #c9c9c9;
  display: -webkit-box;
  -webkit-line-clamp: 4;
  -webkit-box-orient: vertical;
  overflow: hidden;
  white-space: pre-line;
}
.ch-sched { margin-top: 6px; }
.ch-sched-row {
  display: flex;
  gap: 12px;
  align-items: baseline;
  padding: 4px 0;
  font-size: 13.5px;
  min-width: 0;
}
.ch-time { flex: none; color: #a0a0a0; font-variant-numeric: tabular-nums; }
.play-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
/* botón partido estilo MA: play + chevron pegados, un solo bloque */
.split-btn { display: inline-flex; align-items: center; height: 40px; }
.split-btn .v-btn { border-radius: 0; min-width: 0; }
.split-btn .split-main { border-radius: 8px 0 0 8px; }
.split-btn .split-chev {
  border-radius: 0 8px 8px 0;
  border-left: 1px solid rgba(0, 0, 0, 0.28);
  width: 40px;
}
.play-msg { color: #8fd19e; }
</style>
