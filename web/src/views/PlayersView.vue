<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { players, refreshPlayers, nowPlaying, stopOn, pauseOn, resumeOn } from '../lib/players'

const { t } = useI18n()
const ha = ref(null)
const history = ref([])
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }
const scanning = ref(false)
async function scanHa() {
  scanning.value = true
  try {
    const r = await api.post('/api/players/scan')
    await refreshPlayers()
    toast(r.added ? t('players.scanFound', { n: r.added }) : t('players.scanNone'))
  } catch (e) { toast(e.message || String(e)) } finally { scanning.value = false }
}

async function load() {
  ha.value = await api.get('/api/ha/status').catch(() => null)
  await refreshPlayers()
  history.value = await api.get('/api/play/history').catch(() => [])
}
onMounted(load)

// --- alta / edición de reproductor ---
const dialog = ref(false)
const editing = ref(null)          // null = alta; player = edición avanzada
const blank = () => ({ name: '', kind: 'generic', play_service: '',
                       stop_service: '', members: [],
                       darr_norm: { vh: '', vb: '', vmr: '', ab: '', ac: '' } })
const form = ref(blank())
// candidatos a miembro: cualquier reproductor que no sea grupo
const memberCandidates = () => players.value.filter((p) => p.kind !== 'group')
const nameOf = (id) => players.value.find((p) => p.id === id)?.name ?? `#${id}`
function openAdd() {
  editing.value = null
  form.value = blank()
  dialog.value = true
}
function openEdit(p) {
  editing.value = p
  const n = p.darr_norm || {}
  form.value = { name: p.name, kind: p.kind, play_service: '', stop_service: '',
                 members: [...(p.members || [])],
                 darr_norm: { vh: n.vh ?? '', vb: n.vb || '', vmr: n.vmr || '',
                              ab: n.ab || '', ac: n.ac ?? '' } }
  dialog.value = true
}
function toggleMember(id, on) {
  const s = new Set(form.value.members)
  if (on) s.add(id); else s.delete(id)
  form.value.members = [...s]
}
// calidad de TV (darr_norm) en el diálogo: presets legibles sobre los
// campos finos de abajo. «Original» copia el stream tal cual (lo máximo
// para TVs 4K por cable); recodificar alivia redes finas.
const TV_QUALITY = [
  { key: 'original', icon: 'mdi-creation', vh: 0, vb: '', vmr: '' },
  { key: 'smooth', icon: 'mdi-feather', vh: 540, vb: '2200k', vmr: '2600k' },
  { key: 'hd', icon: 'mdi-high-definition', vh: 720, vb: '3500k', vmr: '4500k' },
]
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
async function save() {
  try {
    if (editing.value) {
      if (editing.value.kind === 'group') {
        await api.put(`/api/players/${editing.value.id}`, { members: form.value.members })
      } else {
        // en edición solo viaja el darr_norm (el nombre/perfil no se tocan)
        await api.put(`/api/players/${editing.value.id}`, { darr_norm: form.value.darr_norm })
      }
    } else {
      await api.post('/api/players', form.value)
    }
    dialog.value = false
    await refreshPlayers()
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
</script>

<template>
  <div class="w-100">
    <v-snackbar v-model="snackbar.show" timeout="3000" location="bottom right"
                timer="#1e7d37">{{ snackbar.text }}</v-snackbar>

    <!-- estado de HA -->
    <v-card variant="flat" color="#1e1e1e" class="pa-4 mb-4">
      <div class="d-flex align-center" style="gap: 12px">
        <v-icon color="primary">mdi-home-automation</v-icon>
        <div style="flex: 1">
          <div class="text-subtitle-1">{{ t('players.haTitle') }}</div>
          <div class="text-body-2 text-medium-emphasis">
            <template v-if="!ha?.configured">{{ t('players.haNotConfigured') }}</template>
            <template v-else-if="ha.ok">{{ t('players.haOk', { as: ha.as }) }}</template>
            <template v-else>{{ t('players.haFail', { error: ha.error || '' }) }}</template>
          </div>
        </div>
      </div>
    </v-card>

    <!-- reproductores -->
    <div class="d-flex align-center mb-2">
      <span class="text-subtitle-1" style="flex: 1">{{ t('players.title') }}</span>
      <v-btn variant="text" icon="mdi-magnify" :loading="scanning"
             :title="t('players.scanHa')" @click="scanHa" />
      <v-btn variant="text" prepend-icon="mdi-plus" @click="openAdd">
        {{ t('players.add') }}
      </v-btn>
    </div>
    <div v-for="p in players" :key="p.id" class="pl-row">
      <v-icon size="26" :color="stateOf(p).playing ? 'primary' : 'grey'">
        {{ p.kind === 'group' ? 'mdi-television-classic'
           : p.kind === 'ha' || p.kind === 'techo5' ? 'mdi-home-automation'
           : 'mdi-television-play' }}
      </v-icon>
      <div style="min-width: 0; flex: 1">
        <div class="d-flex align-center" style="gap: 8px">
          <span class="text-body-1">{{ p.name }}</span>
          <v-chip v-if="p.builtin" size="x-small" variant="outlined">builtin</v-chip>
          <v-chip v-if="p.kind === 'group'" size="x-small" variant="outlined" color="primary">
            {{ t('players.kindGroup') }}
          </v-chip>
        </div>
        <div class="text-caption text-medium-emphasis text-truncate">
          {{ p.kind === 'group'
               ? (p.members || []).map(nameOf).join(' · ')
               : p.profile }}
          <template v-if="stateOf(p).title">
            · <span :class="{ 'text-primary': stateOf(p).playing }">
                {{ stateOf(p).title }}
              </span>
          </template>
        </div>
      </div>
      <template v-if="stateOf(p).playing || stateOf(p).paused">
        <v-btn v-if="stateOf(p).playing" icon variant="text" size="small"
               :title="t('play.pause')" @click="pauseOn(p.id)">
          <v-icon size="18">mdi-pause</v-icon>
        </v-btn>
        <v-btn v-if="stateOf(p).paused" icon variant="text" size="small"
               :title="t('play.resume')" @click="resumeOn(p.id)">
          <v-icon size="18">mdi-play</v-icon>
        </v-btn>
        <v-btn icon variant="text" size="small"
               :title="t('play.stop')" @click="stopOn(p.id)">
          <v-icon size="18">mdi-stop</v-icon>
        </v-btn>
      </template>
      <v-btn icon variant="text" size="small"
             :title="t('players.edit')" @click="openEdit(p)">
        <v-icon size="18">mdi-cog-outline</v-icon>
      </v-btn>
      <v-btn v-if="!p.builtin" icon variant="text" size="small"
             :title="t('common.delete')" @click="del(p)">
        <v-icon size="18">mdi-delete-outline</v-icon>
      </v-btn>
    </div>

    <!-- historial -->
    <div class="text-subtitle-1 mt-6 mb-2">{{ t('players.history') }}</div>
    <div v-if="!history.length" class="text-body-2 text-medium-emphasis">
      {{ t('players.noHistory') }}
    </div>
    <div v-for="(h, i) in history.slice(0, 12)" :key="i" class="hist-row">
      <span class="text-truncate" style="flex: 1">{{ h.title }}</span>
      <span class="hist-dim">{{ h.player }}</span>
      <span class="hist-dim">{{ h.via_proxy ? t('play.viaProxy') : t('play.viaDirect') }}</span>
      <span class="hist-dim">{{ fmtTime(h.started_at) }}</span>
    </div>

    <!-- alta / ajustes -->
    <v-dialog v-model="dialog" max-width="460">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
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
                              variant="accordion" class="mt-2">
            <v-expansion-panel>
              <v-expansion-panel-title class="text-body-2">
                {{ t('players.advanced') }}
              </v-expansion-panel-title>
              <v-expansion-panel-text>
                <div class="text-caption text-medium-emphasis mb-1">
                  {{ t('players.tvQuality') }}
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
                <!-- canales de audio al normalizar: cada aparato sabe lo que
                     tiene (altavoz de mesita ≠ barra 7.1); vacío = tal cual -->
                <v-select v-model="form.darr_norm.ac" :label="t('players.darrAc')"
                          variant="outlined" density="compact" clearable
                          :items="[{ title: t('players.darrAcOrig'), value: 0 },
                                   { title: t('players.darrAcMono'), value: 1 },
                                   { title: t('players.darrAcStereo'), value: 2 },
                                   { title: '5.1', value: 6 }, { title: '7.1', value: 8 }]" />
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
  gap: 14px;
  padding: 10px 8px;
  border-radius: 8px;
}
.pl-row:hover { background: rgba(255, 255, 255, 0.04); }
.hist-row {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 6px 8px;
  font-size: 13px;
}
.hist-dim { color: #a0a0a0; font-size: 12px; white-space: nowrap; }
.mem-row {
  display: flex; align-items: center; gap: 8px;
  font-size: 14px; min-height: 34px; cursor: pointer;
}
.mem-row :deep(.v-checkbox-btn) { width: auto; flex: none; margin: 0; }
</style>
