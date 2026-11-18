<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarAction, toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import PreheatConfig from '../components/PreheatConfig.vue'

const PH_DEFAULT = { enabled: false, mode: 'new', schedule: 'night',
                     start: '02:00', end: '07:00', lang: 'es', prio: 0 }

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const srcId = computed(() => route.params.srcId)

const src = ref(null) // {id, kind, name, sub, config, status}
const fields = ref({}) // copia editable de config
const ph = ref({ ...PH_DEFAULT }) // bloque de precalentado
const busy = ref(false)
const error = ref('')
const renaming = ref(false)
const snackbar = ref({ show: false, text: '', color: 'green' })
function toast(text, color = 'green') {
  snackbar.value = { show: true, text, color }
}

const ICONS = {
  local: { icon: 'mdi-harddisk', color: '#42a5f5' },
  nfs: { icon: 'mdi-nas', color: '#66bb6a' },
  cifs: { icon: 'mdi-folder-network', color: '#ab47bc' },
  dispatcharr: { icon: 'mdi-television-classic', color: '#ff7043' },
}
// name vive en la cabecera (lápiz); aquí solo los campos de conexión
const FORMS = {
  local: ['path'],
  nfs: ['server', 'export', 'options'],
  cifs: ['server', 'share', 'username', 'password', 'options'],
  dispatcharr: ['url', 'username', 'password'],
}
const STATUS = {
  ok: { color: 'success', label: 'sourceDetail.statusRunning' },
  mounted: { color: 'success', label: 'sourceDetail.statusMounted' },
  down: { color: 'warning', label: 'sourceDetail.statusDown' },
  missing: { color: 'error', label: 'sourceDetail.statusMissing' },
}
const hintFor = (f) => (f === 'password' && src.value
  ? t('sourceDetail.passwordKeep')
  : t(`sourcesHub.hints.${f}`))

// toolbar: esta vista solo aporta la miga; sin acción ni menú propios
// (cada vista fija los tres refs para que nada pueda quedar "pegado" de otra)
let myCrumb = ''
let disposed = false
function setCrumb(v) { myCrumb = v; toolbarCrumb.value = v }
toolbarAction.value = null
toolbarMenu.value = null
toolbarCrumb.value = ''
onUnmounted(() => {
  disposed = true
  if (toolbarCrumb.value === myCrumb) toolbarCrumb.value = ''
})

async function load() {
  try {
    src.value = await api.get(`/api/sources/${srcId.value}`)
    fields.value = { ...src.value.config }
    ph.value = { ...PH_DEFAULT, ...(src.value.config.preheat || {}) }
    if (!disposed) setCrumb(src.value.name)
  } catch (e) {
    toast(e.message || String(e), 'error')
  }
}
onMounted(load)

async function save() {
  busy.value = true
  error.value = ''
  try {
    const r = await api.put(`/api/sources/${srcId.value}`,
                            { name: src.value.name, ...fields.value,
                              preheat: ph.value })
    if (r.warning) toast(t('sourceDetail.warning', { err: r.warning }), 'warning')
    else toast(t('sourceDetail.saved'))
    src.value = r
    fields.value = { ...r.config }
    ph.value = { ...PH_DEFAULT, ...(r.config.preheat || {}) }
    setCrumb(r.name)
  } catch (e) {
    error.value = e.message || String(e)
  } finally {
    busy.value = false
  }
}

function openBrowse() {
  const to = src.value.kind === 'dispatcharr'
    ? `/browse/darr/${src.value.id}` : `/browse/fs/${src.value.id}`
  router.push(to)
}

// --- baja ---
const confirmDel = ref(false)
async function delSource() {
  await api.delete(`/api/sources/${srcId.value}`)
  router.push('/settings/sources')
}
</script>

<template>
  <div class="w-100">
    <v-snackbar v-model="snackbar.show" timeout="4000" location="bottom right"
                :color="snackbar.color" timer="#1e7d37">
      <div class="d-flex align-center" style="gap: 8px">
        <v-icon size="18">
          {{ snackbar.color === 'green' ? 'mdi-check-circle-outline'
             : 'mdi-alert-circle-outline' }}
        </v-icon>
        <span>{{ snackbar.text }}</span>
      </div>
    </v-snackbar>

    <template v-if="src">
      <!-- cabecera de fuente, como la de proveedor en MA -->
      <v-card variant="flat" color="#1e1e1e" class="pa-4 mb-4">
        <div class="d-flex align-center flex-wrap" style="gap: 16px">
          <v-avatar color="#282a2d" size="52">
            <v-icon size="28" :color="ICONS[src.kind]?.color">{{ ICONS[src.kind]?.icon }}</v-icon>
          </v-avatar>
          <div style="min-width: 0; flex: 1">
            <div class="d-flex align-center flex-wrap" style="gap: 10px">
              <input v-if="renaming" v-model="src.name" class="rename-input"
                     @keyup.enter="renaming = false" @blur="renaming = false" />
              <span v-else class="text-h6">{{ src.name }}</span>
              <v-btn icon variant="text" size="x-small" :title="t('sourceDetail.rename')"
                     @click="renaming = !renaming">
                <v-icon size="15">mdi-pencil-outline</v-icon>
              </v-btn>
              <v-chip v-if="STATUS[src.status]" :color="STATUS[src.status].color"
                      size="x-small" variant="flat" prepend-icon="circle">
                {{ t(STATUS[src.status].label) }}
              </v-chip>
            </div>
            <div class="src-desc mt-1">{{ t(`sourcesHub.kindDesc.${src.kind}`) }}</div>
            <div class="src-desc text-truncate">{{ src.sub }}</div>
          </div>
          <v-menu :offset="8" location="bottom end">
            <template #activator="{ props }">
              <v-btn v-bind="props" icon variant="text">
                <v-icon>mdi-dots-vertical</v-icon>
              </v-btn>
            </template>
            <v-list density="compact" min-width="200" class="py-1">
              <v-list-item prepend-icon="mdi-folder-open-outline" @click="openBrowse">
                <v-list-item-title>{{ t('sourceDetail.openBrowse') }}</v-list-item-title>
              </v-list-item>
              <v-list-item prepend-icon="mdi-delete-outline" @click="confirmDel = true">
                <v-list-item-title class="text-error">{{ t('sourcesHub.remove') }}</v-list-item-title>
              </v-list-item>
            </v-list>
          </v-menu>
        </div>
      </v-card>

      <!-- ajustes de conexión -->
      <v-card variant="flat" color="#1e1e1e" class="pa-4">
        <div class="d-flex align-center mb-4" style="gap: 10px">
          <v-icon size="20" color="primary">mdi-cog-outline</v-icon>
          <span class="text-subtitle-1">{{ t('sourceDetail.settings') }}</span>
        </div>
        <v-alert v-if="error" type="error" variant="tonal" density="compact"
                 class="mb-3" style="font-size: 13px">
          {{ error }}
        </v-alert>
        <v-text-field v-for="f in FORMS[src.kind]" :key="f"
                      v-model="fields[f]"
                      :label="t(`sourcesHub.fields.${f}`)"
                      :type="f === 'password' ? 'password' : 'text'"
                      :hint="hintFor(f)"
                      persistent-hint variant="outlined" density="compact"
                      class="mb-4" />
      </v-card>

      <!-- precalentado de subtítulos (no aplica a Dispatcharr) -->
      <v-card v-if="src.kind !== 'dispatcharr'" variant="flat" color="#1e1e1e"
              class="pa-4 mt-4">
        <PreheatConfig :cfg="ph" />
      </v-card>

      <div class="d-flex justify-end mt-4">
        <v-btn color="primary" variant="flat" prepend-icon="mdi-content-save-outline"
               :loading="busy" @click="save">
          {{ t('common.save') }}
        </v-btn>
      </div>
    </template>

    <!-- confirmación de baja -->
    <v-dialog v-model="confirmDel" max-width="380">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <v-card-title class="text-h6">{{ t('sourcesHub.remove') }}</v-card-title>
        <v-card-text class="text-body-2">
          {{ t('sourcesHub.removeConfirm', { name: src?.name || '' }) }}
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="confirmDel = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="error" @click="delSource">{{ t('common.delete') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.src-desc {
  font-size: 12.5px;
  color: #a0a0a0;
}
.rename-input {
  background: #282a2d;
  border: 1px solid rgba(255, 255, 255, 0.25);
  border-radius: 6px;
  color: inherit;
  font-size: 1.15rem;
  font-weight: 500;
  padding: 2px 10px;
  outline: none;
  max-width: 340px;
}
</style>
