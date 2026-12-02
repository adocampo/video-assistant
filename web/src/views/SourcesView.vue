<script setup>
import { computed, onMounted, onUnmounted, ref, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import PreheatConfig from '../components/PreheatConfig.vue'
import { toolbarAction, toolbarMenu, toolbarCrumb, crumbs } from '../lib/toolbar'

const { t } = useI18n()
const accounts = ref([])
const live = ref([])
const loadingLive = ref(false)
const selected = ref([])
const adding = ref(false)
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

// --- pin flow: conectar cuenta Plex ---
const pinDialog = ref(false)
const pin = ref(null)
const pinStatus = ref('pending') // pending | expired | error
let poll = null

async function startPin() {
  pinDialog.value = true
  pin.value = null
  pinStatus.value = 'pending'
  try {
    pin.value = await api.post('/api/plex/pin')
    poll = setInterval(pollPin, 2000)
  } catch {
    pinStatus.value = 'error'
  }
}
async function pollPin() {
  if (!pin.value) return
  let r
  try {
    r = await api.get(`/api/plex/pin/${pin.value.id}`)
  } catch {
    return // pico de red: seguimos intentando
  }
  if (r.status === 'claimed') {
    stopPoll()
    pinDialog.value = false
    toast(t('sources.pinSuccess'))
    loadAll()
  } else if (r.status === 'expired') {
    stopPoll()
    pinStatus.value = 'expired'
  }
}
function stopPoll() { if (poll) { clearInterval(poll); poll = null } }
function closePin() { stopPoll(); pinDialog.value = false }
onUnmounted(stopPoll)

// --- datos ---
async function loadAccounts() { accounts.value = await api.get('/api/plex/accounts') }
async function loadLive() {
  loadingLive.value = true
  try {
    live.value = await api.get('/api/plex/libraries')
  } finally {
    loadingLive.value = false
  }
}
async function loadAll() { await Promise.all([loadAccounts(), loadLive()]) }
onMounted(loadAll)

// botón de refresco en el toolbar (con guarda: no pisar la acción de otra vista)
let myAction = null
watchEffect(() => {
  myAction = { icon: 'mdi-refresh', title: t('sources.refresh'), onClick: loadLive }
  toolbarAction.value = myAction
})
// el toolbar es determinista: esta vista fija los tres refs
toolbarMenu.value = null
toolbarCrumb.value = ''
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.sources.title'), to: '/settings/sources' },
                { title: t('sourcesHub.kinds.plex') }]
onUnmounted(() => { if (toolbarAction.value === myAction) toolbarAction.value = null })

const grouped = computed(() => {
  const g = {}
  for (const r of live.value) (g[r.server] ??= []).push(r)
  return g
})
const refOf = (r) => `${r.account_id}:${r.machine_id}:${r.key}`

async function addSelected() {
  adding.value = true
  try {
    await api.post('/api/plex/libraries', { refs: selected.value })
    selected.value = []
    await loadLive()
  } finally {
    adding.value = false
  }
}
async function removeLib(r) {
  await api.delete(`/api/libraries/${r.lib_id}`)
  await loadLive()
}

// --- precalentado por librería (config igual que en "Mis librerías") ---
const PH_DEFAULT = { enabled: false, mode: 'new', schedule: 'night',
                     start: '02:00', end: '07:00', lang: 'es', prio: 0 }
const libCfg = ref({})          // lib_id -> preheat config
const phDlg = ref(null)         // {libId, title, cfg, busy}
async function loadLibCfg() {
  try {
    const libs = await api.get('/api/libraries')
    libCfg.value = Object.fromEntries(
      libs.map((l) => [l.id, l.preheat || null]))
  } catch { /* sin config: la rueda mostrará valores por defecto */ }
}
loadLibCfg()
function openPh(r) {
  phDlg.value = {
    libId: r.lib_id, title: r.title, busy: false,
    cfg: { ...PH_DEFAULT, ...(libCfg.value[r.lib_id] || {}) },
  }
}
async function savePh() {
  const d = phDlg.value
  d.busy = true
  try {
    const r = await api.put(`/api/libraries/${d.libId}/preheat`, d.cfg)
    libCfg.value[d.libId] = r.preheat
    phDlg.value = null
    toast(t('sourceDetail.saved'))
  } catch (e) {
    toast(e.message || String(e))
  } finally {
    d.busy = false
  }
}

// --- borrar cuenta (con confirmación) ---
const confirmDel = ref(false)
const delTarget = ref(null)
function askDel(a) { delTarget.value = a; confirmDel.value = true }
async function delAccount() {
  await api.delete(`/api/plex/accounts/${delTarget.value.id}`)
  confirmDel.value = false
  delTarget.value = null
  await loadAll()
}
</script>

<template>
  <div class="w-100">
    <v-snackbar v-model="snackbar.show" timeout="3000" location="bottom right"
                timer="#1e7d37">
      <div class="d-flex align-center" style="gap: 8px">
        <v-icon size="18">mdi-check-circle-outline</v-icon>
        <span>{{ snackbar.text }}</span>
      </div>
    </v-snackbar>

    <!-- Cuentas Plex -->
    <v-row>
      <v-col cols="12" lg="6">
        <v-card class="vass-card" variant="flat">
          <v-card-title class="vass-card-title">{{ t('sources.accounts') }}</v-card-title>
          <v-card-subtitle>{{ t('sources.accountsDesc') }}</v-card-subtitle>
          <v-card-text>
            <div v-if="!accounts.length" class="text-body-2 text-medium-emphasis mb-4">
              {{ t('sources.noAccounts') }}
            </div>
            <div v-for="a in accounts" :key="a.id" class="acct-row">
              <v-avatar color="surface-variant" size="36">
                <v-icon color="#e5a00d" size="20">mdi-plex</v-icon>
              </v-avatar>
              <div style="min-width: 0">
                <div class="text-truncate">{{ a.name }}</div>
                <div v-if="a.email" class="text-caption text-medium-emphasis text-truncate">
                  {{ a.email }}
                </div>
              </div>
              <v-spacer />
              <v-btn icon variant="text" size="small" :title="t('sources.disconnect')"
                     @click="askDel(a)">
                <v-icon size="18">mdi-delete-outline</v-icon>
              </v-btn>
            </div>
            <v-btn color="primary" variant="flat" prepend-icon="mdi-plus" class="mt-2"
                   @click="startPin">
              {{ t('sources.connect') }}
            </v-btn>
          </v-card-text>
        </v-card>
      </v-col>

      <!-- Librerías -->
      <v-col cols="12" lg="6">
        <v-card class="vass-card" variant="flat">
          <v-card-title class="vass-card-title">{{ t('sources.libraries') }}</v-card-title>
          <v-card-subtitle>{{ t('sources.librariesDesc') }}</v-card-subtitle>
          <v-progress-linear v-if="loadingLive" indeterminate color="primary" />
          <v-card-text>
            <div v-if="!loadingLive && !live.length"
                 class="text-body-2 text-medium-emphasis">
              {{ accounts.length ? t('sources.noLive') : t('sources.noLiveNoAcct') }}
            </div>
            <template v-for="(rows, server) in grouped" :key="server">
              <div class="lib-server">{{ server }}</div>
              <div v-for="r in rows" :key="refOf(r)" class="lib-row">
                <v-icon v-if="r.added" size="18" color="#4caf50">mdi-check-circle</v-icon>
                <v-checkbox-btn v-else v-model="selected" :value="refOf(r)"
                                hide-details density="compact" />
                <span class="lib-title">{{ r.title }}</span>
                <v-chip size="x-small" variant="tonal">
                  {{ r.kind === 'movie' ? t('sources.typeMovie') : t('sources.typeShow') }}
                </v-chip>
                <v-spacer />
                <v-icon v-if="libCfg[r.lib_id]?.enabled" size="15" color="#e5a00d"
                        :title="t('preheat.title')">mdi-fire</v-icon>
                <v-btn v-if="r.added" icon variant="text" size="small"
                       :title="t('preheat.title')" @click="openPh(r)">
                  <v-icon size="18">mdi-cog-outline</v-icon>
                </v-btn>
                <v-btn v-if="r.added" icon variant="text" size="small"
                       :title="t('sources.remove')" @click="removeLib(r)">
                  <v-icon size="18">mdi-delete-outline</v-icon>
                </v-btn>
              </div>
            </template>
            <v-btn v-if="selected.length" color="primary" variant="flat" class="mt-4"
                   :loading="adding" @click="addSelected">
              {{ t('sources.addSelected') }} ({{ selected.length }})
            </v-btn>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>

    <!-- Diálogo pin: iniciar sesión en Plex -->
    <v-dialog v-model="pinDialog" max-width="420" persistent>
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ t('sources.pinTitle') }}</v-card-title>
        <v-card-text class="text-center">
          <template v-if="pinStatus !== 'error'">
            <div class="text-body-2 mb-3">{{ t('sources.pinText') }}</div>
            <div class="pin-code" :class="{ 'pin-expired': pinStatus === 'expired' }">
              {{ pin?.code || '····' }}
            </div>
            <v-btn variant="tonal" color="primary" append-icon="mdi-open-in-new"
                   class="mt-3" href="https://plex.tv/link" target="_blank"
                   rel="noopener">
              {{ t('sources.pinOpen') }}
            </v-btn>
            <div v-if="pinStatus === 'expired'" class="text-warning mt-4 text-body-2">
              {{ t('sources.pinExpired') }}
            </div>
            <div v-else class="d-flex align-center justify-center mt-4 text-medium-emphasis"
                 style="gap: 8px">
              <v-progress-circular indeterminate size="16" width="2" />
              <span class="text-body-2">{{ t('sources.pinWaiting') }}</span>
            </div>
          </template>
          <div v-else class="text-error text-body-2">{{ t('sources.pinError') }}</div>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="closePin">{{ t('common.cancel') }}</v-btn>
          <v-btn v-if="pinStatus === 'expired' || pinStatus === 'error'" color="primary"
                 @click="startPin">
            {{ t('sources.pinRetry') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- config de precalentado de la librería -->
    <v-dialog :model-value="!!phDlg" max-width="560"
              @update:model-value="phDlg = null">
      <v-card v-if="phDlg" variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ phDlg.title }}</v-card-title>
        <v-card-text>
          <PreheatConfig :cfg="phDlg.cfg" />
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="phDlg = null">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" variant="flat" :loading="phDlg.busy" @click="savePh">
            {{ t('common.save') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Confirmación: borrar cuenta -->
    <v-dialog v-model="confirmDel" max-width="380">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ t('sources.disconnect') }}</v-card-title>
        <v-card-text class="text-body-2">
          {{ t('sources.disconnectConfirm', { name: delTarget?.name || '' }) }}
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="confirmDel = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="error" @click="delAccount">{{ t('common.delete') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.acct-row {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
}
.lib-server {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: rgba(var(--v-theme-on-surface), 0.62);
  margin: 16px 0 4px;
}
.lib-server:first-child { margin-top: 0; }
.lib-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 4px 6px;
  border-radius: 8px;
}
.lib-row:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.lib-title { font-size: 14px; }
.pin-code {
  font-size: 2rem;
  font-weight: 700;
  letter-spacing: 0.35em;
  font-family: 'JetBrains Mono', 'Fira Code', monospace;
}
.pin-expired { opacity: 0.4; text-decoration: line-through; }
</style>
