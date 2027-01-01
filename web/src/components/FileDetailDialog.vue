<script setup>
import { ref, computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { players, refreshPlayers, playOn, playerIcon, groupInfo, playCtx } from '../lib/players'
import { destinosDisponibles } from '../lib/destinos'
import { langName } from '../lib/langs'
import { fileKey, resumeAt, isWatched, progressPct, markSeen, markUnseen, fmtResume, loadWatch } from '../lib/watch'
import { startTask, updateTask, endTask, isCancelled, cancelTask, taskOf, sharedRun } from '../lib/tasks'
import { srcProviders } from '../lib/providers'
import ProviderBadge from './ProviderBadge.vue'

// Detail for a loose file (local/NFS/CIFS): TMDB by name + play button with
// player choice. With the TMDB key unconfigured or no match, the detail makes
// do with the file name: the dialog exists so a screen can be chosen, not
// just to show a poster.
const props = defineProps({
  open: Boolean,
  file: Object, // { srcId, path, name, size }
})
const emit = defineEmits(['update:open'])

const { t, locale } = useI18n()
const loading = ref(false)
const meta = ref(null) // { match, parsed, configured }
const subs = ref([])   // subtitle tracks of the file
const auds = ref([])   // audio tracks
const subLang = ref('')
const audioLang = ref('')
const playing = ref(false)
const playMsg = ref('')
const brokenPoster = ref(false)

const fmtCh = (n) => n ? `${n - (n >= 6 ? 1 : 0)}.${n >= 6 ? 1 : 0}` : ''
const audioItems = computed(() => [
  { title: t('play.default'), value: '' },
  ...auds.value.map((a) => ({
    title: [langName(a.languageTag) || a.languageTag || t('play.default'),
            (a.codec || '').toUpperCase(), fmtCh(a.channels)]
      .filter(Boolean).join(' · ') + (a.default ? ' ✓' : ''),
    value: String(a.aindex),
  })),
])

// only text can be burned in (the subtitles filter doesn't compose PGS): the
// image ones are listed but off, so it is known they are there
const TEXT_CODECS = ['subrip', 'ass', 'ssa', 'srt', 'webvtt', 'mov_text']
const subItems = computed(() => [
  { title: t('play.subOff'), value: '' },
  ...subs.value.map((s) => ({
    title: `${langName(s.languageTag) || s.languageTag} · ${(s.codec || '').toUpperCase()}`
      + (s.cached ? ' ✓' : '') + (s.forced ? ` ${t('play.subForced')}` : ''),
    value: s.id,
    disabled: !TEXT_CODECS.includes(s.codec),
  })),
])

const match = computed(() => meta.value?.match || null)
const parsed = computed(() => meta.value?.parsed || null)
// origin badge: the file's source type (local | nfs | cifs)
const prov = computed(() => srcProviders().value[props.file?.srcId] || 'other')

const fileName = computed(() =>
  (props.file?.name || '').replace(/\.[a-z0-9]{2,5}$/i, ''))

const title = computed(() => {
  const m = match.value
  if (!m) return fileName.value
  if (m.type === 'episode') return m.episode_title || m.title
  return m.title
})
const showTitle = computed(() =>
  match.value?.type === 'episode' ? match.value.title : '')
const year = computed(() => match.value?.year || parsed.value?.year || '')
const metaLine = computed(() => {
  const m = match.value
  if (!m) return ''
  const bits = [m.year, (m.genres || []).slice(0, 3).join(', ')]
  if (m.type === 'episode') {
    bits.unshift(`T${String(m.season ?? 0).padStart(2, '0')} · `
      + `E${String(m.episode ?? 0).padStart(2, '0')}`)
  }
  return bits.filter(Boolean).join(' · ')
})
const summary = computed(() => match.value?.overview || '')
const poster = computed(() => (brokenPoster.value ? '' : match.value?.poster || ''))

watch(() => [props.open, props.file], async ([on, f]) => {
  if (!on || !f) return
  loading.value = true
  meta.value = null
  subs.value = []
  auds.value = []
  subLang.value = ''
  audioLang.value = ''
  playMsg.value = ''
  subPrep.value = -1
  brokenPoster.value = false
  loadWatch()      // resume asks for the fresh point, not the one from when the page loaded
  try {
    const [m, s] = await Promise.all([
      api.get(`/api/meta/lookup?src=${f.srcId}&lang=${locale.value}`
        + `&path=${encodeURIComponent(f.path)}`),
      api.get(`/api/fs/${f.srcId}/tracks?path=${encodeURIComponent(f.path)}`)
        .catch(() => ({ audio: [], subs: [] })),
    ])
    meta.value = m
    subs.value = s.subs || []
    auds.value = s.audio || []
  } catch { meta.value = null }
  finally { loading.value = false }
}, { immediate: true })

// with a group on the bar, the main button plays straight to the primary (+N)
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
// the central filter (§V4.2): loose files carry no DRM knowledge, so every
// destination stays selectable and the backend keeps the last word
const destinos = computed(() => destinosDisponibles(players.value, null))

// Leaves the subs cached before playing: extraction is a full read of the
// file (a long minute over the network), so we show progress and wait.
// true = ready; false = cancelled or failed (it plays without them)
const subPrep = ref(-1)   // -1 idle; 0..100 extracting subtitles
let cancelPrep = false
async function prepareSubs() {
  const tid = `subs:file:${props.file.srcId}:${props.file.path}`
  return sharedRun(tid, async () => {
    const pr = await api.post('/api/subs/prepare', {
      src: props.file.srcId, path: props.file.path, subs: subLang.value,
    })
    if (pr.ready) return true
    subPrep.value = 0
    cancelPrep = false
    // the global bar shows the progress even if the detail is closed
    const title = meta.value?.title || props.file.name
    startTask(tid, t('play.subsPreparingOf', { title, pct: 0 }))
    try {
      for (;;) {
        await new Promise((r) => setTimeout(r, 2000))
        if (cancelPrep || isCancelled(tid)) return false
        let s
        try {
          s = await api.get(`/api/subs/status/${pr.job}`)
        } catch { return true }   // if VASS restarted, move on without waiting more
        subPrep.value = s.pct || 0
        updateTask(tid, { label: t('play.subsPreparingOf', { title, pct: s.pct || 0 }) })
        if (s.state === 'ready') return true
        if (s.state === 'error') return false
      }
    } finally { endTask(tid) }
  })
}

// progress shown: this detail's one or the live global task's (if the
// preparation was launched by a previous detail, the user comes back and sees it too)
const subTid = computed(() => props.file
  ? `subs:file:${props.file.srcId}:${props.file.path}` : '')
const prepPct = computed(() => {
  const tk = taskOf(subTid.value)
  if (tk) return tk.pct ?? 0
  return subPrep.value
})
function cancelSubPrep() {
  cancelPrep = true
  cancelTask(subTid.value)
}

// watching: loose files also store their point and their "watched"
const watchKey = computed(() => props.file
  ? fileKey(props.file.srcId, props.file.path) : '')
const watchKind = computed(() => (showTitle.value ? 'episode' : 'movie'))
const seen = computed(() => isWatched(watchKey.value))
const watchPct = computed(() => (seen.value ? 0 : progressPct(watchKey.value)))
const resumeAsk = ref(null)

async function toggleSeen() {
  if (seen.value) await markUnseen(watchKey.value)
  else await markSeen({ itemKey: watchKey.value, kind: watchKind.value,
                        title: title.value })
}

async function playOnPlayer(p, start = null) {
  if (start === null) {
    const at = resumeAt(watchKey.value)
    if (at) { resumeAsk.value = { at, player: p }; return }
    start = 0
  }
  const resume = start
  resumeAsk.value = null
  playing.value = true
  playMsg.value = ''
  try {
    // requested track still not extracted: better to wait with progress than
    // play dry (extraction is a full read of the file)
    let subsWarn = false
    const tr = subs.value.find((s) => s.id === subLang.value)
    if (subLang.value && tr && !tr.cached) {
      if (!(await prepareSubs())) subsWarn = true
      else tr.cached = true
    }
    const m = match.value
    const metaArg = {
      title: title.value,
      subtitle: m
        ? (showTitle.value
            ? `${showTitle.value} · ${metaLine.value}`
            : metaLine.value)
        : (props.file?.path || ''),
      thumb: m?.poster || '',
      art: m?.backdrop || '',
      ficha: m || null, // the expanded bar paints the detail with this
      watchKind: watchKind.value,
    }
    const r = await playOn(p.id,
      { kind: 'file', src_id: props.file.srcId, path: props.file.path },
      audioLang.value, subLang.value, metaArg, resume)
    emit('update:open', false)
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: subsWarn ? t('play.subsFailed')
        : t('play.started', { title: r.title, player: r.player }),
    }))
  } catch (e) {
    playMsg.value = e.message || String(e)
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: t('play.sendFailed', { error: e.message || String(e) }),
    }))
  } finally {
    playing.value = false
    subPrep.value = -1
  }
}

function close() { emit('update:open', false) }
refreshPlayers()
</script>

<template>
  <v-dialog :model-value="open" max-width="720" class="vass-dialog-fluid"
            @update:model-value="close">
    <v-card variant="flat" color="surface" class="detail-card">
      <div class="detail-head">
        <v-spacer />
        <v-btn icon variant="text" size="small" :title="t('detail.close')"
               @click="close">
          <v-icon>mdi-close</v-icon>
        </v-btn>
      </div>

      <v-progress-linear v-if="loading" indeterminate color="primary" />

      <div v-if="file" class="detail-body">
        <div class="detail-poster">
          <img v-if="poster" :src="poster" loading="lazy" :alt="title"
               @error="brokenPoster = true" />
          <div v-else class="poster-fallback"><v-icon size="40">mdi-filmstrip</v-icon></div>
        </div>

        <div class="detail-info">
          <div v-if="showTitle" class="text-subtitle-2 show-line">{{ showTitle }}</div>
          <div class="text-h5 detail-title">
            <ProviderBadge text :provider="prov" />{{ title }}
            <v-chip v-if="seen" size="x-small" color="success" variant="tonal"
                    class="ml-2" prepend-icon="mdi-check-circle">
              {{ t('watch.watched') }}
            </v-chip>
            <v-chip v-else-if="watchPct" size="x-small" color="primary" variant="tonal"
                    class="ml-2" prepend-icon="mdi-bookmark">
              {{ t('watch.inProgress', { pct: watchPct }) }}
            </v-chip>
          </div>
          <div class="text-body-2 text-medium-emphasis detail-meta">
            <span v-if="metaLine">{{ metaLine }}</span>
            <span v-if="match?.rating" class="star">★ {{ Number(match.rating).toFixed(1) }}</span>
          </div>
          <p v-if="summary" class="text-body-2 detail-summary">{{ summary }}</p>
          <div v-else-if="meta && meta.configured === false" class="hint">
            <v-icon size="14">mdi-information-outline</v-icon>
            <span>{{ t('file.noKey') }}</span>
          </div>
          <div v-else-if="meta && !match" class="hint">
            <v-icon size="14">mdi-information-outline</v-icon>
            <span>{{ t('file.notFound') }}</span>
          </div>
          <div class="filename text-caption">{{ file.path }}</div>

          <div class="play-bar mt-4">
            <v-select v-if="auds.length > 1" v-model="audioLang"
                      :label="t('play.audioTrack')" density="compact" variant="outlined"
                      hide-details class="play-select" :items="audioItems" />
            <v-select v-if="subs.length" v-model="subLang"
                      :label="t('play.subTrack')" density="compact" variant="outlined"
                      hide-details class="play-select" :items="subItems" />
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
                    <v-list-item v-for="d in destinos" :key="d.p.id"
                                 :prepend-icon="playerIcon(d.p)"
                                 :disabled="!d.ok"
                                 @click="d.ok && playOnPlayer(d.p)">
                      <v-list-item-title>{{ d.p.name }}</v-list-item-title>
                      <v-list-item-subtitle>{{ d.p.profile }}</v-list-item-subtitle>
                    </v-list-item>
                  </v-list>
                </v-menu>
              </div>
              <!-- no group: pick the screen on play (MA-style) -->
              <v-menu v-else :offset="8" location="bottom start">
                <template #activator="{ props: mprops }">
                  <v-btn v-bind="mprops" color="primary" variant="flat"
                         prepend-icon="mdi-play" :loading="playing">
                    {{ t('play.playOn') }}
                  </v-btn>
                </template>
                <v-list density="compact" min-width="200" class="py-1">
                  <v-list-item v-for="d in destinos" :key="d.p.id"
                               :prepend-icon="playerIcon(d.p)"
                               :disabled="!d.ok"
                               @click="d.ok && playOnPlayer(d.p)">
                    <v-list-item-title>{{ d.p.name }}</v-list-item-title>
                    <v-list-item-subtitle>{{ d.p.profile }}</v-list-item-subtitle>
                  </v-list-item>
                </v-list>
              </v-menu>
            </template>
            <span v-else class="text-caption text-medium-emphasis">
              {{ t('play.noPlayers') }}
            </span>
            <v-btn variant="text" size="small" class="ml-1"
                   :prepend-icon="seen ? 'mdi-check-circle' : 'mdi-check-circle-outline'"
                   :color="seen ? 'success' : undefined"
                   @click="toggleSeen">
              {{ seen ? t('play.markUnseen') : t('play.markSeen') }}
            </v-btn>
          </div>
          <div v-if="prepPct >= 0" class="mt-2">
            <div class="text-caption text-medium-emphasis">
              {{ t('play.subsPreparing', { pct: prepPct }) }}
            </div>
            <v-progress-linear :model-value="prepPct" height="6" rounded
                               color="primary" class="mt-1" />
            <v-btn size="x-small" variant="text" class="mt-1"
                   @click="cancelSubPrep">{{ t('play.subsSkip') }}</v-btn>
          </div>
          <div v-if="playMsg" class="text-body-2 play-msg mt-2">{{ playMsg }}</div>
        </div>
      </div>
    </v-card>
  <v-dialog :model-value="!!resumeAsk" max-width="420" persistent>
    <v-card v-if="resumeAsk" :title="t('play.resumeQ')" prepend-icon="mdi-bookmark-check">
      <v-card-text>{{ t('play.resumeSub', { time: fmtResume(resumeAsk.at) }) }}</v-card-text>
      <!-- flex-wrap: three buttons don't fit a phone's 420px dialog -->
      <v-card-actions class="flex-wrap justify-end">
        <v-btn variant="text" @click="resumeAsk = null">{{ t('common.cancel') }}</v-btn>
        <v-btn variant="text" prepend-icon="mdi-skip-forward"
               @click="playOnPlayer(resumeAsk.player, 0)">{{ t('play.startOver') }}</v-btn>
        <v-btn color="primary" variant="flat" prepend-icon="mdi-play"
               @click="playOnPlayer(resumeAsk.player, resumeAsk.at)">
          {{ t('play.resumeBtn') }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
  </v-dialog>
</template>

<style scoped>
.detail-card { border-radius: 12px !important; overflow: hidden; }
.detail-head { display: flex; align-items: center; padding: 8px 12px 0; }
.detail-body { display: flex; gap: 24px; padding: 8px 24px 24px; }
.detail-poster {
  flex: none;
  width: 180px;
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-background));
}
.detail-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.detail-info { min-width: 0; flex: 1; }
.show-line { color: rgba(var(--v-theme-on-surface), 0.62); }
.detail-title { font-weight: 600; line-height: 1.2; }
.detail-meta { margin-top: 4px; display: flex; gap: 8px; flex-wrap: wrap; }
.star { color: #e6b545; }
.detail-summary { margin-top: 12px; line-height: 1.5; color: #c9c9c9; }
.hint {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 10px;
  font-size: 12px;
  color: #e0b34c;
}
.filename {
  margin-top: 10px;
  color: #6d6d6d;
  word-break: break-all;
}
.play-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.play-select { max-width: 190px; }
.play-select :deep(.v-field) { min-height: 40px; }
/* MA-style split button: play + chevron stuck together, one single block */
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
