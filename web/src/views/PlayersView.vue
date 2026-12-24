<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { allPlayers, refreshPlayers, nowPlaying, stopOn, pauseOn, resumeOn, playCtx } from '../lib/players'
import { webPlayer } from '../lib/webplayer'
import { histState, canStop, viaLabel } from '../lib/history'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'

const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.players.title') }]
const ha = ref(null)
const showHidden = ref(false)
const hiddenCount = computed(() => allPlayers.value.filter((p) => p.hidden).length)
const listed = computed(() => allPlayers.value.filter((p) => showHidden.value || !p.hidden))
const audioOnly = ref({ count: 0, show: false })
async function loadAudioOnly() {
  audioOnly.value = await api.get('/api/ha/audio-only').catch(() => audioOnly.value)
}
async function setAudioOnly(show) {
  try {
    audioOnly.value = await api.put('/api/ha/audio-only', { show })
    await refreshPlayers()
  } catch (e) { toast(e.message || String(e)) }
}
async function toggleHidden(p) {
  try {
    await api.put(`/api/players/${p.id}`, { hidden: !p.hidden })
    await refreshPlayers()
  } catch (e) { toast(e.message || String(e)) }
}
const history = ref([])
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }
const scanning = ref(false)
async function scanHa() {
  scanning.value = true
  try {
    const r = await api.post('/api/players/scan')
    await refreshPlayers()
    window.dispatchEvent(new CustomEvent('vass:ha-synced'))
    await loadAudioOnly()
    toast(r.added ? t('players.scanFound', { n: r.added }) : t('players.scanNone'))
  } catch (e) { toast(e.message || String(e)) } finally { scanning.value = false }
}

async function load() {
  ha.value = await api.get('/api/ha/status').catch(() => null)
  await refreshPlayers()
  await loadAudioOnly()
  await loadHistory()
}
async function loadHistory() {
  history.value = await api.get('/api/play/history').catch(() => [])
}
onMounted(() => {
  load()
  window.addEventListener('vass:audio-only', loadAudioOnly)
})
onUnmounted(() => window.removeEventListener('vass:audio-only', loadAudioOnly))

// stop from a history row: media_stop to that device (stopOn also covers
// this tab's own <video> when the row is the browser player) and the row
// repaints with the truth — no stale «Reproduciendo» left behind.
const stopping = ref(null)
async function stopRow(h) {
  stopping.value = h.player_id
  try {
    await stopOn(h.player_id)
  } catch (e) {
    toast(e.message || String(e))
  } finally {
    stopping.value = null
    await loadHistory()
  }
}

// kind badge: fixed color per player nature (matches the Sources look).
// label = full description (chip tooltip), short = compact text for the chip
// itself, so the chip column can stay a fixed width
const kindBadge = (p) => p.kind === 'group'
  ? { color: '#7c4dff', label: t('players.kindGroup'), short: t('players.kindGroupShort') }
  : (p.kind === 'ha' || p.kind === 'techo5')
    ? { color: '#43a047', label: 'Home Assistant', short: 'Home Assistant' }
    : { color: '#2979ff', label: t('players.kindGeneric'), short: t('players.kindGenericShort') }
// webplayer availability of a Show (§V4.2): the reasons live in the app's
// translation system (the backend's stable reason_code), never embedded
// prose. Ready shows the announced key systems; not ready shows WHY.
function wpLine(p) {
  if (p.kind !== 'techo5' || !p.webplayer) return ''
  const w = p.webplayer
  if (!w.enabled) return t('players.webplayer.notOptedIn')
  if (w.ready)
    return t('players.webplayer.readyLine',
             { systems: (w.key_systems || []).join(', ') })
  return w.reason_code
    ? t(`players.webplayer.reasons.${w.reason_code}`)
    : (w.reason || t('players.webplayer.unknown'))
}
const kindIcon = (p) => p.kind === 'group' ? 'mdi-television-classic'
  : p.kind === 'ha' || p.kind === 'techo5' ? 'mdi-home-automation'
    : 'mdi-television-play'

// --- player create / edit ---
const dialog = ref(false)
const editing = ref(null)          // null = create; player = advanced editing
const blank = () => ({ name: '', kind: 'generic', play_service: '',
                       stop_service: '', members: [],
                       darr_norm: { vh: '', vb: '', vmr: '', ab: '', ac: '' } })
const form = ref(blank())
// member candidates: any player that is not a group
const memberCandidates = () => allPlayers.value.filter((p) => p.kind !== 'group')
const nameOf = (id) => allPlayers.value.find((p) => p.id === id)?.name ?? `#${id}`
function openAdd() {
  editing.value = null
  form.value = blank()
  qualityPanel.value = undefined      // a new player starts with quality folded
  dialog.value = true
}
// fill the form from a player row (edit dialog). Shared with save() so the
// dialog can be re-populated with what the server kept after a save.
function fillForm(p) {
  const n = p.darr_norm || {}
  form.value = { name: p.name, kind: p.kind, play_service: '', stop_service: '',
                 members: [...(p.members || [])],
                 darr_norm: { vh: n.vh ?? '', vb: n.vb || '', vmr: n.vmr || '',
                              ab: n.ab || '', ac: n.ac ?? '' } }
}
function openEdit(p) {
  editing.value = p
  fillForm(p)
  dialog.value = true
  // open the quality panel once the dialog content has mounted (the panel
  // registers on mount; setting the model before that would be dropped)
  nextTick(() => { qualityPanel.value = 'quality' })
}
function toggleMember(id, on) {
  const s = new Set(form.value.members)
  if (on) s.add(id); else s.delete(id)
  form.value.members = [...s]
}
// Playback quality (darr_norm) in the dialog: readable presets on top of the
// fine-grained fields below. 'Original' copies the stream as-is (the max
// for wired 4K TVs); re-encoding eases up thin networks. The setting is
// global to every playback of this player (TV, VOD and the webplayer's ABR),
// not just Dispatcharr — the key name is historical.
const TV_QUALITY = [
  { key: 'original', icon: 'mdi-creation', vh: 0, vb: '', vmr: '' },
  { key: 'smooth', icon: 'mdi-feather', vh: 540, vb: '2200k', vmr: '2600k' },
  { key: 'hd', icon: 'mdi-high-definition', vh: 720, vb: '3500k', vmr: '4500k' },
  { key: 'fhd', icon: 'mdi-fullscreen', vh: 1080, vb: '7000k', vmr: '9000k' },
]
// basic vs advanced: the presets alone (basic) or the manual fields too
// (advanced). Only the manual fields are hidden, the presets stay as a
// quick way to jump to a known-good value and then fine-tune.
const advancedMode = ref(false)
// the quality panel's expansion state: open it when the edit dialog opens so
// the saved values are on screen right away (owner's ask), instead of a
// collapsed panel that looks like nothing was set
const qualityPanel = ref(undefined)
const quality = computed(() => {
  const vh = Number(form.value.darr_norm.vh || 0)
  const hit = TV_QUALITY.find((q) => q.vh === vh)
  return hit && (!hit.vb || form.value.darr_norm.vb === hit.vb) ? hit.key : 'custom'
})
function setQuality(key) {
  const q = TV_QUALITY.find((x) => x.key === key)
  if (!q) return
  form.value.darr_norm.vh = q.vh
  form.value.darr_norm.vb = q.vb
  form.value.darr_norm.vmr = q.vmr
}
// --- quality at a glance in the player list --------------------------------
// 2200k → 2.2M; 7000k → 7M. Anything unexpected passes through untouched.
const fmtBitrate = (v) => {
  const m = /^(\d+(?:\.\d+)?)k?$/.exec(String(v ?? '').trim())
  if (!m) return String(v ?? '')
  const n = Number(m[1])
  return n >= 1000 ? `${+(n / 1000).toFixed(1)}M` : `${n}k`
}
const AC_LABELS = { 0: 'players.darrAcOrig', 1: 'players.darrAcMono',
                    2: 'players.darrAcStereo', 6: '5.1', 8: '7.1' }
// chip text: the preset name when the values match one, plus the resolution
// and the video bitrate — the owner asked for those to be visible in the list
function qualityChip(p) {
  const n = p.darr_norm || {}
  const vh = Number(n.vh || 0)
  if (!vh) return t('players.q.original')
  const hit = TV_QUALITY.find((q) => q.vh === vh && (!q.vb || (n.vb || '') === q.vb))
  const parts = []
  if (hit) parts.push(t(`players.q.${hit.key}`))
  parts.push(`${vh}p`)
  if (n.vb) parts.push(fmtBitrate(n.vb))
  return parts.join(' · ')
}
// tooltip: the whole darr_norm in plain words (what the chip abbreviates)
function qualityDetail(p) {
  const n = p.darr_norm || {}
  const bits = []
  const vh = Number(n.vh || 0)
  bits.push(vh ? `${vh}p` : t('players.q.original'))
  if (n.vb) bits.push(`${t('players.darrVb')} ${fmtBitrate(n.vb)}`)
  if (n.vmr) bits.push(`${t('players.darrVmr')} ${fmtBitrate(n.vmr)}`)
  if (n.ab) bits.push(`${t('players.darrAb')} ${fmtBitrate(n.ab)}`)
  const ac = AC_LABELS[n.ac]
  if (ac) bits.push(`${t('players.darrAc')}: ${t(ac)}`)
  return bits.join(' · ')
}
async function save() {
  try {
    if (editing.value) {
      if (editing.value.kind === 'group') {
        await api.put(`/api/players/${editing.value.id}`, { members: form.value.members })
      } else {
        // in edit mode only darr_norm is sent (name/profile are not touched)
        await api.put(`/api/players/${editing.value.id}`, { darr_norm: form.value.darr_norm })
      }
    }
    // save and close: the owner expects the dialog to go away after saving.
    // Nothing feels lost — reopening the player shows the saved values with
    // the quality panel already open (openEdit + qualityPanel)
    dialog.value = false
    await refreshPlayers()
    toast(t('players.saved'))
  } catch (e) { toast(e.message || String(e)) }
}
async function del(p) {
  try {
    await api.delete(`/api/players/${p.id}`)
    await refreshPlayers()
  } catch (e) { toast(e.message || String(e)) }
}

const stateOf = (p) => nowPlaying.value.find((n) => n.id === p.id) || {}
const fmtTime = (iso) => new Date(iso).toLocaleString(undefined,
  { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
// history row: 'Show · S1 · E2' when it's an episode, the title otherwise
const histTitle = (h) => h.watch_kind === 'episode' && h.show
  ? `${h.show} · ${t('players.seasonEp', { s: h.season ?? '?', e: h.ep ?? '?' })}`
  : h.title
const stateChip = (s) => ({
  playing: { color: 'success', label: t('players.statePlaying') },
  paused: { color: 'warning', label: t('players.statePaused') },
  stopped: { color: 'grey', label: t('players.stateStopped') },
  done: { color: 'primary', label: t('players.stateDone') },
  desconocido: { color: 'grey', label: t('players.stateUnknown') },
}[s] || { color: 'grey', label: s })
// the row's honest state: the server already asked HA for the live ones;
// this tab's own <video> is the one truth only we know (the browser player
// has no HA sensor to ask)
const histStateOf = (h) => histState(h, {
  browserPlayerId: allPlayers.value.find((p) => p.kind === 'browser')?.id,
  webActive: webPlayer.active, webPlaying: webPlayer.playing,
})
</script>

<template>
  <div class="w-100 mx-auto" style="max-width: 1100px">
    <v-snackbar v-model="snackbar.show" timeout="3000" location="bottom right"
                timer="#1e7d37">
      <div class="d-flex align-center" style="gap: 8px">
        <v-icon size="18">mdi-check-circle-outline</v-icon>
        <span>{{ snackbar.text }}</span>
      </div>
    </v-snackbar>

    <!-- players -->
    <SectionCard icon="mdi-tune" color="#00bfa5" :title="t('players.title')"
                 :desc="t('players.desc')">
      <template #actions>
        <v-chip v-if="ha?.ok" size="small" variant="tonal" color="success" class="mr-2">
          <v-icon start size="15">mdi-home-automation</v-icon>{{ ha.as }}
        </v-chip>
        <v-chip v-else-if="ha?.configured" size="small" variant="tonal" color="error"
                class="mr-2" :title="ha.error">
          <v-icon start size="15">mdi-home-automation</v-icon>{{ t('players.haFailShort') }}
        </v-chip>
        <v-btn icon variant="text" size="small" :loading="scanning"
               :title="t('players.scanHa')" @click="scanHa">
          <v-icon size="19">mdi-magnify</v-icon>
        </v-btn>
        <v-btn color="primary" variant="flat" size="small"
               prepend-icon="mdi-plus" @click="openAdd">
          {{ t('players.add') }}
        </v-btn>
      </template>

      <div v-if="!listed.length" class="text-body-2 text-medium-emphasis">
        {{ t('players.none') }}
      </div>
      <div v-for="p in listed" :key="p.id" class="pl-row"
           :class="{ 'pl-hidden': p.hidden }"
           :title="t('players.edit')" @click="openEdit(p)">
        <v-avatar :color="kindBadge(p).color" rounded="lg" size="34">
          <v-icon color="white" size="19">{{ kindIcon(p) }}</v-icon>
        </v-avatar>
        <div style="min-width: 0; flex: 1">
          <div class="text-truncate">{{ p.name }}</div>
          <div class="text-caption text-medium-emphasis text-truncate">
            {{ p.kind === 'group' ? (p.members || []).map(nameOf).join(' · ') : p.profile }}
            <template v-if="stateOf(p).title">
              · <span :class="{ 'text-primary': stateOf(p).playing }">
                  {{ stateOf(p).title }}
                </span>
            </template>
          </div>
          <div v-if="wpLine(p)" class="text-caption text-truncate"
               :class="p.webplayer?.ready ? 'text-info' : 'text-medium-emphasis'">
            {{ wpLine(p) }}
          </div>
        </div>
        <!-- playback controls: the slot is always reserved (invisible when
             nothing is playing) so the chip columns and the gear right of it
             never shift when a player starts/stops -->
        <div class="pl-controls"
             :class="{ 'pl-chip-off': !(stateOf(p).playing || stateOf(p).paused) }">
          <v-btn v-if="stateOf(p).playing" icon variant="text" size="small"
                 :title="t('play.pause')" @click.stop="pauseOn(p.id)">
            <v-icon size="18">mdi-pause</v-icon>
          </v-btn>
          <v-btn v-else icon variant="text" size="small"
                 :title="t('play.resume')" @click.stop="resumeOn(p.id)">
            <v-icon size="18">mdi-play</v-icon>
          </v-btn>
          <v-btn icon variant="text" size="small"
                 :title="t('play.stop')" @click.stop="stopOn(p.id)">
            <v-icon size="18">mdi-stop</v-icon>
          </v-btn>
        </div>
        <!-- chips as right-aligned fixed-width columns, immediately left of
             the gear: kind, builtin (slot kept, invisible, when empty so the
             columns line up), quality. A DRM-support chip can slot in later. -->
        <div class="pl-chips">
          <v-chip class="pl-chip-kind" size="x-small" variant="tonal"
                  :title="kindBadge(p).label" :style="{
                    background: kindBadge(p).color + '33',
                    color: kindBadge(p).color }">
            {{ kindBadge(p).short }}
          </v-chip>
          <v-chip class="pl-chip-builtin" size="x-small" variant="outlined"
                  :class="{ 'pl-chip-off': !p.builtin }">builtin</v-chip>
          <v-chip class="pl-chip-quality" size="x-small" variant="tonal" color="primary"
                  :title="qualityDetail(p)">
            <v-icon start size="13">mdi-tune-variant</v-icon>{{ qualityChip(p) }}
          </v-chip>
        </div>
        <v-btn icon variant="text" size="small"
               :title="t('players.edit')" @click.stop="openEdit(p)">
          <v-icon size="18">mdi-cog-outline</v-icon>
        </v-btn>
        <v-btn icon variant="text" size="small"
               :title="p.hidden ? t('players.show') : t('players.hide')"
               @click.stop="toggleHidden(p)">
          <v-icon size="18">{{ p.hidden ? 'mdi-eye-off-outline' : 'mdi-eye-outline' }}</v-icon>
        </v-btn>
        <v-btn v-if="!p.builtin" icon variant="text" size="small"
               :title="t('common.delete')" @click.stop="del(p)">
          <v-icon size="18">mdi-delete-outline</v-icon>
        </v-btn>
      </div>
      <v-btn v-if="hiddenCount" variant="text" size="small" class="mt-2"
             :prepend-icon="showHidden ? 'mdi-eye-off-outline' : 'mdi-eye-outline'"
             @click="showHidden = !showHidden">
        {{ showHidden ? t('players.concealHidden') : t('players.showHidden', { n: hiddenCount }) }}
      </v-btn>
      <v-btn v-if="audioOnly.count" variant="text" size="small" class="mt-2"
             prepend-icon="mdi-speaker" @click="setAudioOnly(!audioOnly.show)">
        {{ audioOnly.show ? t('players.audioOnly.remove', { n: audioOnly.count })
          : t('players.audioOnly.addAll', { n: audioOnly.count }) }}
      </v-btn>
    </SectionCard>

    <!-- history: table with borders and stripes, more data than before -->
    <SectionCard class="mt-4" icon="mdi-history" color="#7c4dff"
                 :title="t('players.history')">
      <div v-if="!history.length" class="text-body-2 text-medium-emphasis">
        {{ t('players.noHistory') }}
      </div>
      <v-table v-else hover striped class="hist-table rounded-lg">
        <thead>
          <tr>
            <th>{{ t('players.colTitle') }}</th>
            <th>{{ t('players.colPlayer') }}</th>
            <th>{{ t('players.colVia') }}</th>
            <th>{{ t('players.colState') }}</th>
            <th class="text-right">{{ t('players.colWhen') }}</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(h, i) in history.slice(0, 15)" :key="i">
            <td class="text-truncate" style="max-width: 340px">{{ histTitle(h) }}</td>
            <td>{{ h.player }}</td>
            <td>
              <v-chip v-if="viaLabel(h)" size="x-small" variant="tonal" color="grey">
                {{ viaLabel(h) }}
              </v-chip>
              <span v-else class="text-caption text-medium-emphasis">—</span>
            </td>
            <td>
              <v-chip size="x-small" variant="tonal"
                      :color="stateChip(histStateOf(h)).color">
                {{ stateChip(histStateOf(h)).label }}
              </v-chip>
            </td>
            <td class="text-right text-caption text-medium-emphasis text-no-wrap">
              {{ fmtTime(h.started_at) }}
            </td>
            <td class="text-right">
              <!-- a row that is really playing can be stopped from here -->
              <v-btn v-if="canStop(h, histStateOf(h))" icon variant="text" size="small"
                     :loading="stopping === h.player_id" :title="t('players.stopRow')"
                     @click="stopRow(h)">
                <v-icon size="18">mdi-stop-circle-outline</v-icon>
              </v-btn>
            </td>
          </tr>
        </tbody>
      </v-table>
    </SectionCard>

    <!-- create / settings -->
    <v-dialog v-model="dialog" max-width="460">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">
          {{ editing ? `${t('players.edit')} · ${editing.name}` : t('players.add') }}
        </v-card-title>
        <v-card-text>
          <template v-if="!editing">
            <v-text-field v-model="form.name" :label="t('players.name')"
                          variant="outlined" density="compact" class="mb-2" />
            <v-select v-model="form.kind" :label="t('players.kind')"
                      :items="[{ title: 'TECHO5 Show', value: 'techo5' },
                               { title: t('players.kindGeneric'), value: 'generic' },
                               { title: t('players.kindGroup'), value: 'group' }]"
                      variant="outlined" density="compact" class="mb-2" />
            <template v-if="form.kind === 'group'">
              <div class="text-caption text-medium-emphasis mb-1">{{ t('players.members') }}</div>
              <label v-for="m in memberCandidates()" :key="m.id" class="mem-row">
                <v-checkbox-btn :model-value="form.members.includes(m.id)" color="primary"
                                density="compact" hide-details
                                @update:model-value="(v) => toggleMember(m.id, v)" />
                <span>{{ m.name }}</span>
              </label>
            </template>
            <template v-else>
              <v-text-field v-model="form.play_service" :label="t('players.playService')"
                            hint="esphome.salon_play_video" persistent-hint
                            variant="outlined" density="compact" class="mb-2" />
              <v-text-field v-model="form.stop_service" :label="t('players.stopService')"
                            hint="esphome.salon_stop_video" persistent-hint
                            variant="outlined" density="compact" />
            </template>
          </template>
          <template v-else-if="editing.kind === 'group'">
            <div class="text-caption text-medium-emphasis mb-1">{{ t('players.members') }}</div>
            <label v-for="m in memberCandidates()" :key="m.id" class="mem-row">
              <v-checkbox-btn :model-value="form.members.includes(m.id)" color="primary"
                              density="compact" hide-details
                              @update:model-value="(v) => toggleMember(m.id, v)" />
              <span>{{ m.name }}</span>
            </label>
          </template>
          <v-expansion-panels v-if="!editing || editing.kind !== 'group'"
                              v-model="qualityPanel" variant="accordion" class="mt-2">
            <v-expansion-panel value="quality">
              <v-expansion-panel-title class="text-body-2">
                {{ t('players.qualityTitle') }}
              </v-expansion-panel-title>
              <v-expansion-panel-text>
                <!-- novice (presets only) vs advanced (manual fields too):
                     the setting is global to every playback of this player -->
                <div class="d-flex mb-3">
                  <v-btn-toggle v-model="advancedMode" mandatory density="compact"
                                color="primary">
                    <v-btn :value="false" size="small">{{ t('players.modeBasico') }}</v-btn>
                    <v-btn :value="true" size="small">{{ t('players.modeAvanzado') }}</v-btn>
                  </v-btn-toggle>
                </div>
                <div class="d-flex mb-3" style="gap: 8px; flex-wrap: wrap">
                  <v-btn v-for="q in TV_QUALITY" :key="q.key" size="small"
                         :color="quality === q.key ? 'primary' : undefined"
                         :variant="quality === q.key ? 'flat' : 'tonal'"
                         :prepend-icon="quality === q.key
                           ? 'mdi-check-circle' : q.icon"
                         @click="setQuality(q.key)">
                    {{ t(`players.q.${q.key}`) }}
                  </v-btn>
                </div>
                <div class="text-caption text-medium-emphasis mb-2">
                  {{ t(`players.q.${quality}Hint`) }}
                </div>
                <template v-if="advancedMode">
                  <v-text-field v-model="form.darr_norm.vh" :label="t('players.darrVh')"
                                type="number" variant="outlined" density="compact" class="mb-2" />
                  <div class="d-flex" style="gap: 8px">
                    <v-text-field v-model="form.darr_norm.vb" :label="t('players.darrVb')"
                                  variant="outlined" density="compact" />
                    <v-text-field v-model="form.darr_norm.vmr" :label="t('players.darrVmr')"
                                  variant="outlined" density="compact" />
                    <v-text-field v-model="form.darr_norm.ab" :label="t('players.darrAb')"
                                  variant="outlined" density="compact" />
                  </div>
                  <!-- audio channels when normalizing: every device knows what
                       it has (bedside speaker ≠ 7.1 soundbar); empty = as-is -->
                  <v-select v-model="form.darr_norm.ac" :label="t('players.darrAc')"
                            variant="outlined" density="compact" clearable
                            :items="[{ title: t('players.darrAcOrig'), value: 0 },
                                     { title: t('players.darrAcMono'), value: 1 },
                                     { title: t('players.darrAcStereo'), value: 2 },
                                     { title: '5.1', value: 6 }, { title: '7.1', value: 8 }]" />
                </template>
              </v-expansion-panel-text>
            </v-expansion-panel>
          </v-expansion-panels>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="dialog = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" :disabled="!editing && !form.name" @click="save">
            {{ t('common.save') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.pl-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px;
  border-radius: 8px;
  cursor: pointer;
}
.pl-row:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
/* playback-controls slot: always occupies the same width (buttons hidden
   via visibility when nothing plays) so the chips right of it don't shift */
.pl-controls { display: flex; align-items: center; gap: 12px; flex: none; }
/* the list chips sit as fixed-width columns immediately left of the gear,
   so they line up vertically across rows instead of floating with the
   name's length; short labels are centered inside their column */
.pl-chips { display: flex; align-items: center; gap: 6px; flex: none; }
.pl-chips .v-chip { justify-content: center; flex: none; }
.pl-chip-kind { width: 108px; }
.pl-chip-builtin { width: 62px; }
.pl-chip-quality { min-width: 146px; }
.pl-chip-off { visibility: hidden; }
.hist-table { border: 1px solid rgba(var(--v-theme-on-surface), 0.09); }
.hist-table th { font-size: 12px; letter-spacing: 0.03em; text-transform: uppercase;
                 color: rgba(var(--v-theme-on-surface), 0.62); }
.mem-row {
  display: flex; align-items: center; gap: 8px;
  font-size: 14px; min-height: 34px; cursor: pointer;
}
.mem-row :deep(.v-checkbox-btn) { width: auto; flex: none; margin: 0; }
.pl-hidden { opacity: .55; }
</style>
