<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarAction, toolbarMenu, toolbarCrumb, crumbs } from '../lib/toolbar'
import PreheatConfig from '../components/PreheatConfig.vue'
import ContentScanResult from '../components/ContentScanResult.vue'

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
let myCrumbs = []
let disposed = false
function setCrumb(name) {
  if (disposed) return
  myCrumbs = [{ title: t('settings.title'), to: '/settings' },
              { title: t('settings.sources.title'), to: '/settings/sources' },
              { title: name }]
  crumbs.value = myCrumbs
}
toolbarAction.value = null
toolbarMenu.value = null
toolbarCrumb.value = ''
onUnmounted(() => {
  disposed = true
  if (crumbs.value === myCrumbs) crumbs.value = []
})

async function load() {
  try {
    src.value = await api.get(`/api/sources/${srcId.value}`)
    fields.value = { ...src.value.config }
    ph.value = { ...PH_DEFAULT, ...(src.value.config.preheat || {}) }
    if (!disposed) setCrumb(src.value.name)
    loadLibs()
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

// --- análisis de contenido (solo fuentes de ficheros) ---
const isFs = computed(() => ["local", "nfs", "cifs"].includes(src.value?.kind))
const scan = ref(null)
const scanBusy = ref(false)
const scanErr = ref('')
async function analyze() {
  scanBusy.value = true
  scanErr.value = ''
  try { scan.value = await api.get(`/api/sources/${srcId.value}/content-scan`) }
  catch (e) { scanErr.value = e.message || String(e) }
  finally { scanBusy.value = false }
}

// --- librerías sobre esta fuente de ficheros ---
const libs = ref([])
async function loadLibs() {
  if (!isFs.value) return
  try { libs.value = await api.get(`/api/fs/${srcId.value}/libraries`) }
  catch { libs.value = [] }
}

const libDlg = ref(false)
const libForm = ref({ path: '', title: '', kind: 'movie' })
const libBusy = ref(false)
const libErr = ref('')
function openLibDlg() {
  // si ya hay análisis, predispón el tipo según lo que guarda la fuente
  libForm.value = { path: '', title: '',
                    kind: scan.value?.verdict === 'shows' ? 'show' : 'movie' }
  libErr.value = ''
  libDlg.value = true
}

// --- explorador de carpetas para la ruta de la librería ---
const pickOpen = ref(false)
const pickPath = ref('')
const pickEntries = ref([])
const pickBusy = ref(false)
const pickErr = ref('')
async function lsTo(rel) {
  pickBusy.value = true
  pickErr.value = ''
  try {
    const r = await api.get(`/api/fs/${srcId.value}/ls`, { path: rel })
    pickEntries.value = (r.entries || []).filter((e) => e.dir)
    pickPath.value = rel
  } catch (e) { pickErr.value = e.message || String(e) }
  finally { pickBusy.value = false }
}
function openPicker() {
  pickOpen.value = true
  lsTo(libForm.value.path || '')
}
function pickEnter(e) {
  lsTo(`${pickPath.value}/${e.name}`.replace(/^\/+/, ''))
}
function pickUp() {
  const parts = pickPath.value.split('/').filter(Boolean)
  parts.pop()
  lsTo(parts.join('/'))
}
function pickHere() {
  libForm.value.path = pickPath.value
  pickOpen.value = false
}

async function addLib() {
  libBusy.value = true
  libErr.value = ''
  try {
    await api.post(`/api/fs/${srcId.value}/libraries`, libForm.value)
    libDlg.value = false
    toast(t('fsLibs.added'))
    await loadLibs()
  } catch (e) { libErr.value = e.message || String(e) }
  finally { libBusy.value = false }
}
const delLibTarget = ref(null)
async function delLib() {
  await api.delete(`/api/libraries/${delLibTarget.value.id}`).catch(() => {})
  delLibTarget.value = null
  await loadLibs()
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
          <v-avatar color="surface-variant" size="52">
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

      <!-- contenido: ¿series o pelis? (solo fuentes de ficheros) -->
      <v-card v-if="isFs" variant="flat" color="#1e1e1e" class="pa-4 mt-4">
        <div class="d-flex align-center mb-1" style="gap: 10px">
          <v-icon size="20" color="primary">mdi-radar</v-icon>
          <span class="text-subtitle-1">{{ t('contentScan.title') }}</span>
          <v-spacer />
          <v-btn size="small" variant="tonal" prepend-icon="mdi-magnify"
                 :loading="scanBusy" @click="analyze">
            {{ t('contentScan.analyze') }}
          </v-btn>
        </div>
        <template v-if="scanBusy">
          <v-progress-linear indeterminate color="primary" class="mt-2" />
          <div class="text-body-2 mt-2">{{ t('contentScan.analyzing') }}</div>
        </template>
        <v-alert v-else-if="scanErr" type="error" variant="tonal" density="compact"
                 class="mt-2" style="font-size: 13px">
          {{ t('contentScan.error', { err: scanErr }) }}
        </v-alert>
        <ContentScanResult v-else-if="scan" :res="scan" class="mt-2" />
        <div v-else class="text-body-2 text-medium-emphasis">
          {{ t('contentScan.idle') }}
        </div>
      </v-card>

      <!-- librerías de esta fuente (series/pelis de ficheros) -->
      <v-card v-if="isFs" variant="flat" color="#1e1e1e" class="pa-4 mt-4">
        <div class="d-flex align-center mb-1" style="gap: 10px">
          <v-icon size="20" color="primary">mdi-bookshelf</v-icon>
          <span class="text-subtitle-1">{{ t('fsLibs.title') }}</span>
          <v-spacer />
          <v-btn size="small" variant="tonal" prepend-icon="mdi-plus"
                 @click="openLibDlg">{{ t('fsLibs.add') }}</v-btn>
        </div>
        <div v-if="!libs.length" class="text-body-2 text-medium-emphasis mt-1">
          {{ t('fsLibs.empty') }}
        </div>
        <div v-for="l in libs" :key="l.id"
             class="d-flex align-center fslib-row">
          <v-icon size="18" :color="l.kind === 'show' ? '#42a5f5' : '#e5a00d'">
            {{ l.kind === 'show' ? 'mdi-television-classic' : 'mdi-filmstrip' }}
          </v-icon>
          <span class="ms-2 text-body-1">{{ l.title }}</span>
          <span class="text-caption text-medium-emphasis ms-2">
            /{{ l.path }}
          </span>
          <v-spacer />
          <v-btn icon size="x-small" variant="text" :title="t('fsLibs.remove')"
                 @click="delLibTarget = l">
            <v-icon size="16">mdi-delete-outline</v-icon>
          </v-btn>
        </div>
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

    <!-- alta de librería en fuente de ficheros -->
    <v-dialog v-model="libDlg" max-width="460">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ t('fsLibs.add') }}</v-card-title>
        <v-card-text>
          <div class="d-flex align-center" style="gap: 8px">
            <v-text-field :model-value="libForm.path ? '/' + libForm.path : ''"
                          :label="t('fsLibs.path')"
                          :placeholder="t('fsLibs.rootName')"
                          readonly variant="outlined" density="compact"
                          hide-details class="flex-grow-1" />
            <v-btn variant="tonal" height="40" prepend-icon="mdi-folder-search-outline"
                   @click="openPicker">{{ t('fsLibs.browse') }}</v-btn>
          </div>
          <div class="text-caption text-medium-emphasis mt-1 mb-4">
            {{ t('fsLibs.pathHint') }}
          </div>
          <v-text-field v-model="libForm.title" :label="t('fsLibs.titleField')"
                        :hint="t('fsLibs.titleHint')" persistent-hint
                        variant="outlined" density="compact" class="mb-4" />
          <v-btn-toggle v-model="libForm.kind" density="compact" mandatory
                        divided>
            <v-btn value="movie" size="small">
              <v-icon size="16" class="mr-1">mdi-filmstrip</v-icon>
              {{ t('fsLibs.kindMovie') }}
            </v-btn>
            <v-btn value="show" size="small">
              <v-icon size="16" class="mr-1">mdi-television-classic</v-icon>
              {{ t('fsLibs.kindShow') }}
            </v-btn>
          </v-btn-toggle>
          <v-alert v-if="libErr" type="error" variant="tonal" density="compact"
                   class="mt-4" style="font-size: 13px">{{ libErr }}</v-alert>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="libDlg = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" :loading="libBusy" @click="addLib">
            {{ t('fsLibs.add') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- explorador de carpetas de la fuente -->
    <v-dialog v-model="pickOpen" max-width="520">
      <v-card variant="flat" color="surface" class="pa-2">
        <div class="d-flex align-center" style="gap: 6px; padding: 4px 6px">
          <v-icon size="20">mdi-folder-network-outline</v-icon>
          <span class="text-h6">{{ t('fsLibs.pickTitle') }}</span>
          <v-spacer />
          <v-btn icon size="small" variant="text" :title="t('common.back')"
                 :disabled="!pickPath || pickBusy" @click="pickUp">
            <v-icon>mdi-arrow-up</v-icon>
          </v-btn>
        </div>
        <div class="text-caption text-medium-emphasis px-4 pb-1">
          {{ pickPath ? '/' + pickPath : t('fsLibs.rootName') }}
        </div>
        <v-progress-linear v-if="pickBusy" indeterminate color="primary" />
        <v-alert v-if="pickErr" type="error" variant="tonal" density="compact"
                 class="mx-4" style="font-size: 13px">{{ pickErr }}</v-alert>
        <v-list density="compact" style="max-height: 340px; overflow: auto">
          <v-list-item v-for="e in pickEntries" :key="e.name"
                       prepend-icon="mdi-folder-outline" :title="e.name"
                       @click="pickEnter(e)" />
          <div v-if="!pickBusy && !pickEntries.length && !pickErr"
               class="text-body-2 text-medium-emphasis pa-4">
            {{ t('fsLibs.pickEmpty') }}
          </div>
        </v-list>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="pickOpen = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" variant="flat" @click="pickHere">
            {{ t('fsLibs.pickHere') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- quito la librería, no la fuente: el contenido sigue donde estaba -->
    <v-dialog v-model="delLibTarget" max-width="380">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ t('fsLibs.remove') }}</v-card-title>
        <v-card-text class="text-body-2">
          {{ t('fsLibs.removeConfirm', { title: delLibTarget?.title || '' }) }}
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="delLibTarget = null">{{ t('common.cancel') }}</v-btn>
          <v-btn color="error" @click="delLib">{{ t('common.delete') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- confirmación de baja -->
    <v-dialog v-model="confirmDel" max-width="380">
      <v-card variant="flat" color="surface" class="pa-2">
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
.fslib-row {
  padding: 6px 4px;
  border-top: 1px solid #2a2a2a;
}
.src-desc {
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.62);
}
.rename-input {
  background: rgb(var(--v-theme-surface-variant));
  border: 1px solid rgba(var(--v-theme-on-surface), 0.25);
  border-radius: 6px;
  color: inherit;
  font-size: 1.15rem;
  font-weight: 500;
  padding: 2px 10px;
  outline: none;
  max-width: 340px;
}
</style>
