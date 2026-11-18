<script setup>
import { onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { players, refreshPlayers, nowPlaying, stopOn } from '../lib/players'

const { t } = useI18n()
const ha = ref(null)
const history = ref([])
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

async function load() {
  ha.value = await api.get('/api/ha/status').catch(() => null)
  await refreshPlayers()
  history.value = await api.get('/api/play/history').catch(() => [])
}
onMounted(load)

// --- alta de reproductor ---
const dialog = ref(false)
const form = ref({ name: '', kind: 'generic', play_service: '', stop_service: '' })
async function add() {
  try {
    await api.post('/api/players', form.value)
    dialog.value = false
    form.value = { name: '', kind: 'generic', play_service: '', stop_service: '' }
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
      <v-btn variant="text" prepend-icon="mdi-plus" @click="dialog = true">
        {{ t('players.add') }}
      </v-btn>
    </div>
    <div v-for="p in players" :key="p.id" class="pl-row">
      <v-icon size="26" :color="stateOf(p).playing ? 'primary' : 'grey'">
        mdi-television-play
      </v-icon>
      <div style="min-width: 0; flex: 1">
        <div class="d-flex align-center" style="gap: 8px">
          <span class="text-body-1">{{ p.name }}</span>
          <v-chip v-if="p.builtin" size="x-small" variant="outlined">builtin</v-chip>
        </div>
        <div class="text-caption text-medium-emphasis text-truncate">
          {{ p.profile }}
          <template v-if="stateOf(p).title">
            · <span :class="{ 'text-primary': stateOf(p).playing }">
                {{ stateOf(p).title }}
              </span>
          </template>
        </div>
      </div>
      <v-btn v-if="stateOf(p).playing" variant="text" size="small"
             prepend-icon="mdi-stop" @click="stopOn(p.id)">
        {{ t('play.stop') }}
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

    <!-- alta -->
    <v-dialog v-model="dialog" max-width="460">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <v-card-title class="text-h6">{{ t('players.add') }}</v-card-title>
        <v-card-text>
          <v-text-field v-model="form.name" :label="t('players.name')"
                        variant="outlined" density="compact" class="mb-2" />
          <v-select v-model="form.kind" :label="t('players.kind')"
                    :items="[{ title: 'TECHO5 Show', value: 'techo5' },
                             { title: t('players.kindGeneric'), value: 'generic' }]"
                    variant="outlined" density="compact" class="mb-2" />
          <v-text-field v-model="form.play_service" :label="t('players.playService')"
                        hint="esphome.salon_play_video" persistent-hint
                        variant="outlined" density="compact" class="mb-2" />
          <v-text-field v-model="form.stop_service" :label="t('players.stopService')"
                        hint="esphome.salon_stop_video" persistent-hint
                        variant="outlined" density="compact" />
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="dialog = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" :disabled="!form.name" @click="add">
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
</style>
