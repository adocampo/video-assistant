<script setup>
import { computed, onMounted, onUnmounted, ref, watchEffect } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarAction, toolbarMenu, toolbarCrumb } from '../lib/toolbar'

const { t, n } = useI18n()
const router = useRouter()
const sources = ref([])
const q = ref('')
const view = ref(localStorage.getItem('va-sources-view') || 'list')
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

const ICONS = {
  plex: { icon: 'mdi-plex', color: '#e5a00d' },
  local: { icon: 'mdi-harddisk', color: '#42a5f5' },
  nfs: { icon: 'mdi-nas', color: '#66bb6a' },
  cifs: { icon: 'mdi-folder-network', color: '#ab47bc' },
  dispatcharr: { icon: 'mdi-television-classic', color: '#ff7043' },
}

// Plex siempre primero, como en MA
const all = computed(() => [
  { kind: 'plex', id: 'plex', name: 'Plex', sub: t('sourcesHub.plexDesc') },
  ...sources.value.map((s) => ({
    ...s, sub: `${t(`sourcesHub.kindDesc.${s.kind}`)} · ${s.sub}`,
  })),
])
const shown = computed(() => {
  const s = q.value.trim().toLowerCase()
  return s ? all.value.filter((x) => x.name.toLowerCase().includes(s)) : all.value
})

function toggleView() {
  view.value = view.value === 'list' ? 'grid' : 'list'
  localStorage.setItem('va-sources-view', view.value)
}
let myAction = null
watchEffect(() => {
  myAction = {
    icon: view.value === 'list' ? 'mdi-view-grid-outline' : 'mdi-view-list-outline',
    title: view.value === 'list' ? t('settings.viewGrid') : t('settings.viewList'),
    onClick: toggleView,
  }
  toolbarAction.value = myAction
})
// el toolbar es determinista: esta vista fija los tres refs (lo que no usa, a vacío)
toolbarMenu.value = null
toolbarCrumb.value = ''
onUnmounted(() => { if (toolbarAction.value === myAction) toolbarAction.value = null })

async function load() { sources.value = await api.get('/api/sources') }
onMounted(load)

// clic en la fila → configurar la fuente (como MA); Plex tiene subpágina propia
function open(s) {
  if (s.kind === 'plex') router.push('/settings/sources/plex')
  else router.push(`/settings/sources/${s.id}`)
}
// "Abrir" del menú → explorar el contenido en Browse
function browse(s) {
  if (s.kind === 'plex') router.push('/browse')
  else if (s.kind === 'dispatcharr') router.push(`/browse/darr/${s.id}`)
  else router.push(`/browse/fs/${s.id}`)
}

// --- alta: selector de tipo → formulario ---
const picker = ref(false)
const form = ref(null) // { kind, fields: {...}, busy, error }
const FORMS = {
  local: ['name', 'path'],
  nfs: ['name', 'server', 'export', 'options'],
  cifs: ['name', 'server', 'share', 'username', 'password', 'options'],
  dispatcharr: ['name', 'url', 'username', 'password'],
}
function openPicker() { picker.value = true }
function openForm(kind) {
  picker.value = false
  form.value = { kind, fields: {}, busy: false, error: '' }
}
async function submit() {
  const f = form.value
  f.busy = true
  f.error = ''
  try {
    await api.post(`/api/sources/${f.kind}`, f.fields)
    form.value = null
    toast(t('sourcesHub.added'))
    await load()
  } catch (e) {
    f.error = e.message || String(e)
  } finally {
    f.busy = false
  }
}

// --- baja ---
const confirmDel = ref(false)
const delTarget = ref(null)
function askDel(s) { delTarget.value = s; confirmDel.value = true }
async function delSource() {
  await api.delete(`/api/sources/${delTarget.value.id}`)
  confirmDel.value = false
  await load()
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

    <!-- buscador + añadir (como MA) -->
    <div class="d-flex align-center flex-wrap" style="gap: 12px">
      <v-text-field v-model="q" :placeholder="t('sourcesHub.search')"
                    variant="outlined" density="compact" hide-details
                    prepend-inner-icon="mdi-magnify" clearable
                    style="max-width: 340px" />
      <v-spacer />
      <v-btn color="primary" variant="flat" prepend-icon="mdi-plus" @click="openPicker">
        {{ t('sourcesHub.add') }}
      </v-btn>
    </div>
    <div class="text-body-2 text-medium-emphasis mt-3 mb-1">
      {{ n('sourcesHub.total', { count: shown.length }) }}
    </div>

    <!-- ============ vista lista ============ -->
    <div v-if="view === 'list'" class="rows">
      <div v-for="s in shown" :key="`${s.kind}-${s.id}`" class="src-row"
           @click="open(s)">
        <v-avatar color="#282a2d" size="40" :style="{ background: 'transparent' }">
          <v-icon size="26" :color="ICONS[s.kind].color">{{ ICONS[s.kind].icon }}</v-icon>
        </v-avatar>
        <div class="row-text">
          <div class="row-title">{{ s.name }}</div>
          <div class="row-sub text-truncate">{{ s.sub }}</div>
        </div>
        <v-spacer />
        <v-menu :offset="8" location="bottom end">
          <template #activator="{ props }">
            <v-btn v-bind="props" icon variant="text" size="small"
                   @click.stop>
              <v-icon size="18">mdi-dots-vertical</v-icon>
            </v-btn>
          </template>
          <v-list density="compact" min-width="180" class="py-1">
            <v-list-item prepend-icon="mdi-folder-open-outline"
                         @click="browse(s)">
              <v-list-item-title>{{ t('sourcesHub.open') }}</v-list-item-title>
            </v-list-item>
            <v-list-item v-if="s.kind !== 'plex'" prepend-icon="mdi-delete-outline"
                         @click.stop="askDel(s)">
              <v-list-item-title class="text-error">
                {{ t('sourcesHub.remove') }}
              </v-list-item-title>
            </v-list-item>
          </v-list>
        </v-menu>
      </div>
    </div>

    <!-- ============ vista tarjetas ============ -->
    <div v-else class="src-grid">
      <v-card v-for="s in shown" :key="`${s.kind}-${s.id}`" class="src-card"
             variant="flat" @click="open(s)">
        <div class="d-flex align-center" style="gap: 14px">
          <v-avatar color="#282a2d" size="44">
            <v-icon size="22" :color="ICONS[s.kind].color">{{ ICONS[s.kind].icon }}</v-icon>
          </v-avatar>
          <div style="min-width: 0">
            <div class="src-title">{{ s.name }}</div>
            <div class="src-sub text-truncate">{{ s.sub }}</div>
          </div>
          <v-spacer />
          <v-btn v-if="s.kind !== 'plex'" icon variant="text" size="small"
                 :title="t('sourcesHub.remove')" @click.stop="askDel(s)">
            <v-icon size="18">mdi-delete-outline</v-icon>
          </v-btn>
        </div>
      </v-card>
    </div>

    <!-- selector de tipo de fuente -->
    <v-dialog v-model="picker" max-width="420">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <v-card-title class="text-h6">{{ t('sourcesHub.add') }}</v-card-title>
        <v-list variant="flat" color="transparent" density="compact" class="py-0">
          <v-list-item v-for="(meta, kind) in ICONS" :key="kind"
                       :disabled="kind === 'plex'" @click="openForm(kind)">
            <template #prepend>
              <v-icon :color="meta.color">{{ meta.icon }}</v-icon>
            </template>
            <v-list-item-title>{{ t(`sourcesHub.kinds.${kind}`) }}</v-list-item-title>
            <v-list-item-subtitle>{{ t(`sourcesHub.kindDesc.${kind}`) }}</v-list-item-subtitle>
          </v-list-item>
        </v-list>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="picker = false">{{ t('common.cancel') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- formulario de alta -->
    <v-dialog :model-value="!!form" max-width="460"
              @update:model-value="form = null">
      <v-card v-if="form" variant="flat" color="grey-darken-4" class="pa-2">
        <v-card-title class="text-h6">
          {{ t('sourcesHub.addForm', { kind: t(`sourcesHub.kinds.${form.kind}`) }) }}
        </v-card-title>
        <v-card-text>
          <v-alert v-if="form.error" type="error" variant="tonal" density="compact"
                   class="mb-3" style="font-size: 13px">
            {{ form.error }}
          </v-alert>
          <v-text-field v-for="f in FORMS[form.kind]" :key="f"
                        v-model="form.fields[f]"
                        :label="t(`sourcesHub.fields.${f}`)"
                        :type="f === 'password' ? 'password' : 'text'"
                        :hint="t(`sourcesHub.hints.${f}`)"
                        persistent-hint variant="outlined" density="compact"
                        class="mb-3" />
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="form = null">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" :loading="form.busy" @click="submit">
            {{ t('common.save') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- confirmación de baja -->
    <v-dialog v-model="confirmDel" max-width="380">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <v-card-title class="text-h6">{{ t('sourcesHub.remove') }}</v-card-title>
        <v-card-text class="text-body-2">
          {{ t('sourcesHub.removeConfirm', { name: delTarget?.name || '' }) }}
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
/* filas estilo MA: icono + título + sub + tres puntos */
.rows { display: flex; flex-direction: column; }
.src-row {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 10px 8px;
  border-radius: 8px;
  cursor: pointer;
  min-width: 0;
}
.src-row:hover { background: rgba(255, 255, 255, 0.05); }
.row-text { min-width: 0; }
.row-title { font-size: 15px; }
.row-sub {
  font-size: 12.5px;
  color: #a0a0a0;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.src-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 14px;
  margin-top: 4px;
}
.src-card {
  background: #232323 !important;
  border-radius: 12px !important;
  padding: 16px;
  cursor: pointer;
}
.src-card:hover { background: #2a2a2a !important; }
.src-title { font-size: 15px; font-weight: 500; }
.src-sub { font-size: 12.5px; color: #a0a0a0; }
</style>
