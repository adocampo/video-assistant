<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarMenu, toolbarCrumb, crumbs } from '../lib/toolbar'
import { useHubView } from '../lib/hubview'
import PreheatConfig from '../components/PreheatConfig.vue'
import ContentScanResult from '../components/ContentScanResult.vue'

const { t, n } = useI18n()
const router = useRouter()
const sources = ref([])
const q = ref('')
const view = useHubView('vass-sources-view', 'list')
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

// --- precalentado: estado global + control manual ---
const PH_DEFAULT = { enabled: false, mode: 'new', schedule: 'night',
                     start: '02:00', end: '07:00', lang: 'es', prio: 0 }
const ph = ref(null)
async function loadPh() {
  try { ph.value = await api.get('/api/preheat/status') } catch { /* sin datos */ }
}
let phTimer = null
const phAny = computed(() => ph.value?.scopes?.some((s) => s.enabled))
const phChip = computed(() => {
  const s = ph.value
  if (!s) return null
  if (s.paused) return { color: 'warning', icon: 'mdi-pause-circle-outline', label: t('preheat.paused') }
  if (s.current) return { color: 'primary', icon: 'mdi-cog-sync-outline', label: t('preheat.running', { title: s.current.title }) }
  return { color: 'grey-darken-1', icon: 'mdi-cog-outline', label: t('preheat.idle') }
})
async function phToggle() {
  await api.post(ph.value.paused ? '/api/preheat/start' : '/api/preheat/stop')
  await loadPh()
}
async function phScan() {
  await api.post('/api/preheat/scan')
  toast(t('preheat.scanQueued'))
}

const ICONS = {
  plex: { icon: 'mdi-plex', color: '#e5a00d' },
  local: { icon: 'mdi-harddisk', color: '#42a5f5' },
  nfs: { icon: 'mdi-nas', color: '#66bb6a' },
  cifs: { icon: 'mdi-folder-network', color: '#ab47bc' },
  dispatcharr: { icon: 'mdi-television-classic', color: '#ff7043' },
  plugin: { icon: 'mdi-puzzle-outline', color: '#7e57c2' },
}

// --- plugins: una entrada por plugin, expandible ---------------------------
// El plugin YA es la fuente: no hay alta que dar. La fila trae el interruptor
// del plugin entero (el mismo enable/disable de la página de Plugins) y, al
// expandirla, los proveedores con su propio interruptor, el formulario de
// configuración declarado en el manifest (genérico) y, si el plugin expone
// router con /login y /status, el botón de sesión de su servicio.
const plugins = ref([])     // status completo: providers_detail, config_schema, router
const expanded = ref(null)  // plugin expandido
const cfg = ref(null)       // {fields, busy, error} del formulario de config
const login = ref(null)     // {state, busy, error} de la sesión del servicio
async function loadPlugins() {
  try { plugins.value = await api.get('/api/plugins') } catch { plugins.value = [] }
}
async function togglePlugin(pid, enabled) {
  try {
    await api.post(`/api/plugins/${pid}/${enabled ? 'enable' : 'disable'}`)
    await loadPlugins()
  } catch (e) { toast(e.message || String(e)) }
}
async function toggleProvider(pid, prov, enabled) {
  try {
    await api.post(`/api/plugins/${pid}/providers/${prov.id}/${enabled ? 'enable' : 'disable'}`)
    prov.enabled = enabled
  } catch (e) { toast(e.message || String(e)) }
}
async function toggleExpand(p) {
  if (expanded.value === p.id) {
    expanded.value = null; cfg.value = null; login.value = null
    return
  }
  expanded.value = p.id
  cfg.value = null
  login.value = null
  const schema = p.config_schema || []
  if (schema.length) {
    try {
      const cur = await api.get(`/api/plugins/${p.id}/config`)
      cfg.value = {
        fields: Object.fromEntries(schema.map((f) => [f.key, cur[f.key] ?? ''])),
        busy: false, error: '',
      }
    } catch {
      cfg.value = { fields: {}, busy: false, error: t('sourcesHub.cfgNoAccess') }
    }
  }
  if (p.router) {
    // convención: un plugin con router propio que expose <router>/status ofrece
    // el botón de sesión en su ficha de fuente (<router>/login al pulsar)
    try {
      login.value = { state: await api.get(`${p.router}/status`), busy: false, error: '' }
    } catch { login.value = null }
  }
}
async function saveCfg(p) {
  cfg.value.busy = true
  cfg.value.error = ''
  try {
    await api.put(`/api/plugins/${p.id}/config`, { patch: { ...cfg.value.fields } })
    toast(t('sourcesHub.cfgSaved'))
  } catch (e) {
    cfg.value.error = e.message || String(e)
  } finally {
    cfg.value.busy = false
  }
}
async function doLogin(p) {
  login.value.busy = true
  login.value.error = ''
  try {
    const r = await api.post(`${p.router}/login`)
    login.value.state = { ...(login.value.state || {}), logged: true, user: r.user }
    toast(t('sourcesHub.loginOk'))
  } catch (e) {
    login.value.error = e.message || String(e)
    try { login.value.state = await api.get(`${p.router}/status`) } catch { /* el error alcanza */ }
  } finally {
    login.value.busy = false
  }
}
const enabled = (p) => p.state !== 'disabled'
function expandFromGrid(p) {
  view.value = 'list'
  localStorage.setItem('vass-sources-view', 'list')
  if (expanded.value !== p.id) toggleExpand(p)
}
const shownPlugins = computed(() => {
  const s = q.value.trim().toLowerCase()
  return s ? plugins.value.filter((p) => (p.name || '').toLowerCase().includes(s)) : plugins.value
})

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

// el toolbar es determinista: esta vista fija los refs que no usa el hook
toolbarMenu.value = null
toolbarCrumb.value = ''
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.sources.title') }]
onMounted(loadPh)
phTimer = setInterval(loadPh, 10000)
onUnmounted(() => clearInterval(phTimer))

async function load() { sources.value = await api.get('/api/sources') }
onMounted(load)
onMounted(loadPlugins)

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
  form.value = { kind, fields: {}, preheat: { ...PH_DEFAULT },
                 busy: false, error: '' }
}
// --- navegador de carpetas del servidor (campo Path de fuentes locales) ---
const browser = ref(false)
const fsBrowse = ref({ path: '/', parent: null, dirs: [], error: '' })
async function lsDir(p) {
  try {
    fsBrowse.value = await api.get('/api/fsdirs', { path: p })
  } catch (e) {
    fsBrowse.value = { ...fsBrowse.value, error: e?.message || String(e) }
  }
}
function openBrowser() {
  browser.value = true
  const cur = String(form.value?.fields.path || '').trim()
  lsDir(cur.startsWith('/') ? cur : '/')
}
function pickDir() {
  if (form.value) form.value.fields.path = fsBrowse.value.path
  browser.value = false
}
async function submit() {
  const f = form.value
  f.busy = true
  f.error = ''
  try {
    const body = f.kind === 'dispatcharr'
      ? f.fields
      : { ...f.fields, preheat: f.preheat }
    const created = await api.post(`/api/sources/${f.kind}`, body)
    form.value = null
    await load()
    // fuente de ficheros recién alta: ¿qué guarda? (series/pelis) para
    // saber a qué librería mandarla
    if (['local', 'nfs', 'cifs'].includes(f.kind)) startScan(created.id, created.name)
    else toast(t('sourcesHub.added'))
  } catch (e) {
    f.error = e.message || String(e)
  } finally {
    f.busy = false
  }
}

// --- análisis de contenido post-alta ---
const scanDlg = ref(false)
const scanBusy = ref(false)
const scanRes = ref(null)
const scanErr = ref('')
const scanSrc = ref(null)   // {id, name} de la fuente analizada
async function startScan(id, name) {
  scanDlg.value = true
  scanBusy.value = true
  scanRes.value = null
  scanErr.value = ''
  scanSrc.value = { id, name }
  try { scanRes.value = await api.get(`/api/sources/${id}/content-scan`) }
  catch (e) { scanErr.value = e.message || String(e) }
  finally { scanBusy.value = false }
}

// veredicto claro (todo series o todo pelis): crear la librería en la raíz
// sin tener que pasar por el detalle de la fuente
const quickBusy = ref('')
function goSource() {
  scanDlg.value = false
  router.push(`/settings/sources/${scanSrc.value.id}`)
}
async function quickLib(kind) {
  quickBusy.value = kind
  try {
    await api.post(`/api/fs/${scanSrc.value.id}/libraries`,
                   { title: scanSrc.value.name, path: '', kind })
    scanDlg.value = false
    toast(t('fsLibs.added'))
    await load()
  } catch (e) { scanErr.value = e.message || String(e) }
  finally { quickBusy.value = '' }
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

    <!-- precalentado de subtítulos: estado global + control manual -->
    <v-card v-if="ph" variant="flat" color="#1e1e1e" class="pa-4 mb-4">
      <div class="d-flex align-center flex-wrap" style="gap: 10px">
        <v-icon size="20" color="primary">mdi-subtitles</v-icon>
        <span class="text-subtitle-1">{{ t('preheat.title') }}</span>
        <v-chip v-if="phChip" size="x-small" variant="flat" :color="phChip.color"
                :prepend-icon="phChip.icon">
          {{ phChip.label }}
        </v-chip>
        <v-spacer />
        <v-btn size="small" variant="tonal" prepend-icon="mdi-radar"
               @click="phScan">{{ t('preheat.scanNow') }}</v-btn>
        <v-btn size="small" :variant="ph.paused ? 'flat' : 'tonal'"
               :color="ph.paused ? 'success' : 'warning'"
               :prepend-icon="ph.paused ? 'mdi-play' : 'mdi-pause'"
               @click="phToggle">
          {{ ph.paused ? t('preheat.resume') : t('preheat.pause') }}
        </v-btn>
      </div>
      <div class="ph-sub mt-2">
        <template v-if="!phAny">{{ t('preheat.nothing') }}</template>
        <template v-else>
          {{ t('preheat.pendingN', { n: ph.counts.pending }) }} ·
          {{ t('preheat.doneN', { n: ph.counts.done }) }}
          <template v-if="ph.counts.error">
            · {{ t('preheat.errorN', { n: ph.counts.error }) }}
          </template>
        </template>
      </div>
      <div v-for="s in ph.scopes.filter((x) => x.enabled)" :key="s.scope"
           class="ph-sub">
        <v-icon size="14" color="primary">mdi-circle-small</v-icon>
        {{ s.name }} · {{ t(`preheat.mode_${s.mode}`) }} ·
        {{ s.schedule === 'night' ? `${s.start}–${s.end}` : t('preheat.sched_always') }}
        · {{ t('preheat.pendingN', { n: s.pending }) }}
        <span v-if="!s.inWindow" class="text-medium-emphasis">
          ({{ t('preheat.outWindow') }})
        </span>
      </div>
    </v-card>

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
        <v-avatar color="surface-variant" size="40" :style="{ background: 'transparent' }">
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

      <!-- plugins: UNA fila por plugin; al expandirla, sus proveedores con
           su interruptor, la config del manifest y la sesión del servicio -->
      <template v-for="p in shownPlugins" :key="`plug-${p.id}`">
        <div class="src-row" @click="toggleExpand(p)">
          <v-avatar color="surface-variant" size="40" :style="{ background: 'transparent' }">
            <v-icon size="26" color="#7e57c2">mdi-puzzle-outline</v-icon>
          </v-avatar>
          <div class="row-text">
            <div class="row-title">{{ p.name }}</div>
            <div class="row-sub text-truncate">
              {{ t('sourcesHub.pluginProviders', { n: (p.providers_detail || []).length }) }}
              · v{{ p.version }}
              <template v-if="p.state === 'failed'">
                · <span class="text-error">{{ t('plugins.state.failed') }}</span>
              </template>
            </div>
          </div>
          <v-spacer />
          <v-switch hide-details density="compact" inset color="primary" class="mt-0 ms-2"
                    :model-value="enabled(p)" :title="t('sourcesHub.pluginToggle')"
                    @click.stop @update:model-value="togglePlugin(p.id, $event)" />
          <v-icon size="18" class="ms-1 text-medium-emphasis">
            {{ expanded === p.id ? 'mdi-chevron-up' : 'mdi-chevron-down' }}
          </v-icon>
        </div>
        <div v-if="expanded === p.id" class="plug-body">
          <div v-for="pr in p.providers_detail" :key="pr.id" class="plug-prov">
            <v-icon size="16" class="mr-2"
                    :color="pr.enabled && enabled(p) ? 'primary' : 'disabled'"
                    >mdi-puzzle-outline</v-icon>
            <span class="plug-prov-name">{{ pr.title }}</span>
            <v-spacer />
            <v-btn v-if="pr.browsable && pr.enabled && enabled(p)" icon variant="text"
                   size="x-small" :title="t('sourcesHub.open')"
                   @click.stop="router.push(`/browse/plugin/${pr.id}`)">
              <v-icon size="16">mdi-folder-open-outline</v-icon>
            </v-btn>
            <v-switch hide-details density="compact" inset color="primary" class="mt-0"
                      :model-value="pr.enabled" :disabled="!enabled(p)"
                      @click.stop
                      @update:model-value="toggleProvider(p.id, pr, $event)" />
          </div>

          <!-- config declarada en el manifest: formulario genérico -->
          <template v-if="(p.config_schema || []).length && cfg">
            <v-divider class="my-2" />
            <div v-if="cfg.error && !Object.keys(cfg.fields).length"
                 class="text-caption text-medium-emphasis py-1">{{ cfg.error }}</div>
            <template v-else>
              <v-text-field v-for="f in p.config_schema" :key="f.key"
                            v-model="cfg.fields[f.key]"
                            :label="f.label || f.key"
                            :type="f.type === 'password' ? 'password' : 'text'"
                            :hint="f.help" :required="f.required"
                            persistent-hint variant="outlined" density="compact"
                            class="mb-3" />
              <div v-if="cfg.error" class="text-caption text-error mb-2">{{ cfg.error }}</div>
              <v-btn size="small" color="primary" variant="flat" :loading="cfg.busy"
                     prepend-icon="mdi-content-save-outline" @click.stop="saveCfg(p)">
                {{ t('common.save') }}
              </v-btn>
            </template>
          </template>

          <!-- sesión en el servicio del plugin (convención <router>/login) -->
          <template v-if="login">
            <v-divider class="my-2" />
            <div class="d-flex align-center flex-wrap" style="gap: 10px">
              <v-icon size="16" :color="login.state?.logged ? 'success' : 'disabled'">
                {{ login.state?.logged ? 'mdi-account-check' : 'mdi-account-outline' }}
              </v-icon>
              <span class="text-body-2">
                <template v-if="login.state?.logged">
                  {{ t('sourcesHub.loginLoggedAs', { user: login.state.user || '?' }) }}
                </template>
                <template v-else>{{ t('sourcesHub.loginNone') }}</template>
                <template v-if="login.state?.login_error">
                  · <span class="text-error">{{ login.state.login_error }}</span>
                </template>
                <template v-if="login.error">
                  · <span class="text-error">{{ login.error }}</span>
                </template>
              </span>
              <v-spacer />
              <v-btn size="small" variant="tonal" :loading="login.busy"
                     prepend-icon="mdi-login" @click.stop="doLogin(p)">
                {{ t('sourcesHub.pluginLogin') }}
              </v-btn>
            </div>
            <div class="text-caption text-medium-emphasis mt-1">
              {{ t('sourcesHub.pluginLoginHint') }}
            </div>
          </template>
        </div>
      </template>
    </div>

    <!-- ============ vista tarjetas ============ -->
    <div v-else class="src-grid">
      <v-card v-for="s in shown" :key="`${s.kind}-${s.id}`" class="src-card"
             variant="flat" @click="open(s)">
        <div class="d-flex align-center" style="gap: 14px">
          <v-avatar color="surface-variant" size="44">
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
      <v-card v-for="p in shownPlugins" :key="`plug-${p.id}`" class="src-card"
             variant="flat" @click="expandFromGrid(p)">
        <div class="d-flex align-center" style="gap: 14px">
          <v-avatar color="surface-variant" size="44">
            <v-icon size="22" color="#7e57c2">mdi-puzzle-outline</v-icon>
          </v-avatar>
          <div style="min-width: 0">
            <div class="src-title">{{ p.name }}</div>
            <div class="src-sub text-truncate">
              {{ t('sourcesHub.pluginProviders', { n: (p.providers_detail || []).length }) }}
            </div>
          </div>
          <v-spacer />
          <v-switch hide-details density="compact" inset color="primary" class="mt-0"
                    :model-value="enabled(p)"
                    @click.stop @update:model-value="togglePlugin(p.id, $event)" />
        </div>
      </v-card>
    </div>

    <!-- selector de tipo de fuente -->
    <v-dialog v-model="picker" max-width="420">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ t('sourcesHub.add') }}</v-card-title>
        <v-list variant="flat" color="transparent" density="compact" class="py-0">
          <template v-for="(meta, kind) in ICONS" :key="kind">
            <v-list-item v-if="kind !== 'plugin'"
                         :disabled="kind === 'plex'" @click="openForm(kind)">
              <template #prepend>
                <v-icon :color="meta.color">{{ meta.icon }}</v-icon>
              </template>
              <v-list-item-title>{{ t(`sourcesHub.kinds.${kind}`) }}</v-list-item-title>
              <v-list-item-subtitle>{{ t(`sourcesHub.kindDesc.${kind}`) }}</v-list-item-subtitle>
            </v-list-item>
          </template>
        </v-list>
        <!-- plugins instalados: no se «añaden», se encienden. El interruptor
             es el mismo enable/disable de la página de Plugins -->
        <template v-if="plugins.length">
          <v-divider class="my-1" />
          <div class="text-caption text-medium-emphasis px-4 pt-1 pb-1">
            {{ t('sourcesHub.pluginsSection') }}
          </div>
          <v-list variant="flat" color="transparent" density="compact" class="py-0">
            <v-list-item v-for="p in plugins" :key="p.id">
              <template #prepend>
                <v-icon color="#7e57c2">mdi-puzzle-outline</v-icon>
              </template>
              <v-list-item-title>{{ p.name }}</v-list-item-title>
              <v-list-item-subtitle>
                {{ t('sourcesHub.pluginProviders', { n: (p.providers_detail || []).length }) }}
                <template v-if="p.state === 'failed'"> · {{ t('plugins.state.failed') }}</template>
              </v-list-item-subtitle>
              <template #append>
                <v-switch hide-details density="compact" inset color="primary"
                          class="mt-0 ms-2" :model-value="enabled(p)"
                          @update:model-value="togglePlugin(p.id, $event)" />
              </template>
            </v-list-item>
          </v-list>
        </template>
        <div v-else class="text-caption text-medium-emphasis px-4 pb-2">
          {{ t('sourcesHub.pluginsHint') }}
        </div>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="picker = false">{{ t('common.cancel') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- formulario de alta -->
    <v-dialog :model-value="!!form" max-width="460"
              @update:model-value="form = null">
      <v-card v-if="form" variant="flat" color="surface" class="pa-2">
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
                        :append-inner-icon="form.kind === 'local' && f === 'path'
                                            ? 'mdi-folder-open-outline' : undefined"
                        @click:append-inner="openBrowser()"
                        persistent-hint variant="outlined" density="compact"
                        class="mb-3" />
          <v-divider v-if="form.kind !== 'dispatcharr'" class="my-3" />
          <PreheatConfig v-if="form.kind !== 'dispatcharr'" :cfg="form.preheat" />
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="form = null">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" :loading="form.busy" @click="submit">
            {{ t('common.save') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- navegador de carpetas del servidor (campo Path) -->
    <v-dialog v-model="browser" max-width="520">
      <v-card variant="flat" color="surface">
        <v-card-title class="text-subtitle-1 d-flex align-center" style="gap: 8px">
          <v-icon size="18">mdi-folder-network-outline</v-icon>
          {{ t('sourcesHub.browse.title') }}
        </v-card-title>
        <v-card-text class="pt-0">
          <div class="text-caption text-medium-emphasis text-truncate mb-1"
               style="font-family: monospace" :title="fsBrowse.path">
            {{ fsBrowse.path }}
          </div>
          <v-divider />
          <v-list density="compact" nav style="max-height: 340px; overflow-y: auto">
            <v-list-item v-if="fsBrowse.parent" prepend-icon="mdi-arrow-up"
                         :title="'..'" :value="'..'" @click="lsDir(fsBrowse.parent)" />
            <v-list-item v-for="d in fsBrowse.dirs" :key="d.path"
                         prepend-icon="mdi-folder-outline" :title="d.name"
                         :value="d.path" @click="lsDir(d.path)" />
          </v-list>
          <div v-if="fsBrowse.error" class="text-caption text-error mt-1">
            {{ fsBrowse.error }}
          </div>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="browser = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" prepend-icon="mdi-check" @click="pickDir">
            {{ t('sourcesHub.browse.select') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- análisis de contenido tras el alta -->
    <v-dialog v-model="scanDlg" max-width="480">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ t('contentScan.title') }}</v-card-title>
        <v-card-text>
          <template v-if="scanBusy">
            <v-progress-linear indeterminate color="primary" class="mb-3" />
            <div class="text-body-2">{{ t('contentScan.analyzing') }}</div>
          </template>
          <v-alert v-else-if="scanErr" type="error" variant="tonal"
                   density="compact" style="font-size: 13px">
            {{ t('contentScan.error', { err: scanErr }) }}
          </v-alert>
          <ContentScanResult v-else-if="scanRes" :res="scanRes" />
          <!-- veredicto claro: crear la librería de un golpe -->
          <div v-if="scanRes && !scanErr && scanRes.verdict === 'shows'"
               class="mt-4">
            <v-btn color="primary" variant="flat" size="small"
                   :loading="quickBusy === 'show'" prepend-icon="mdi-plus"
                   @click="quickLib('show')">
              {{ t('fsLibs.addAsShow') }}
            </v-btn>
          </div>
          <div v-else-if="scanRes && !scanErr && scanRes.verdict === 'movies'"
               class="mt-4">
            <v-btn color="primary" variant="flat" size="small"
                   :loading="quickBusy === 'movie'" prepend-icon="mdi-plus"
                   @click="quickLib('movie')">
              {{ t('fsLibs.addAsMovie') }}
            </v-btn>
          </div>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" prepend-icon="mdi-bookshelf" @click="goSource">
            {{ t('contentScan.goSource') }}
          </v-btn>
          <v-btn variant="text" @click="scanDlg = false">{{ t('common.close') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- confirmación de baja -->
    <v-dialog v-model="confirmDel" max-width="380">
      <v-card variant="flat" color="surface" class="pa-2">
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
.ph-sub {
  font-size: 12.5px;
  color: #c9c9c9;
  display: flex;
  align-items: center;
  gap: 2px;
  flex-wrap: wrap;
}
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
.src-row:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.row-text { min-width: 0; }
.row-title { font-size: 15px; }
.row-sub {
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.62);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.src-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(300px, 100%), 1fr));
  gap: 14px;
  margin-top: 4px;
}
.src-card {
  background: rgb(var(--v-theme-surface)) !important;
  border-radius: 12px !important;
  padding: 16px;
  cursor: pointer;
}
.src-card:hover { background: #2a2a2a !important; }
.src-title { font-size: 15px; font-weight: 500; }
.src-sub { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
/* cuerpo del plugin expandido: proveedores, config y sesión */
.plug-body {
  margin: 0 8px 8px 56px;
  padding: 6px 14px 12px;
  border-left: 2px solid rgba(126, 87, 194, 0.45);
}
.plug-prov {
  display: flex;
  align-items: center;
  padding: 3px 0;
  min-width: 0;
}
.plug-prov-name {
  font-size: 13.5px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
</style>
