<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarMenu, toolbarCrumb, crumbs } from '../lib/toolbar'
import { useHubView } from '../lib/hubview'
import PreheatConfig from '../components/PreheatConfig.vue'
import ContentScanResult from '../components/ContentScanResult.vue'
import SourceIcon from '../components/SourceIcon.vue'
import { primePluginIcons } from '../lib/plugins'
import { configFields, navigablePlugins, loginSupported, flowPending } from '../lib/plugincfg'

const { t, n } = useI18n()
const router = useRouter()
const sources = ref([])
const q = ref('')
const view = useHubView('vass-sources-view', 'list')
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

// --- preheat: global state + manual control ---
const PH_DEFAULT = { enabled: false, mode: 'new', schedule: 'night',
                     start: '02:00', end: '07:00', lang: 'es', prio: 0 }
const ph = ref(null)
async function loadPh() {
  try { ph.value = await api.get('/api/preheat/status') } catch { /* no data */ }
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

// --- plugins: one entry per plugin, expandable ---------------------------
// The plugin IS the source already: there's nothing to add. The row carries the
// switch for the whole plugin (the same enable/disable as on the Plugins page)
// and, when expanded, the providers with their own switch, the configuration
// form declared in the manifest (generic), and, if the plugin exposes a router
// with /login and /status, the session button for its service.
const plugins = ref([])     // full status: providers_detail, config_schema, router
const expanded = ref(null)  // expanded plugin
const cfg = ref(null)       // {fields, busy, error} of the config form
const login = ref(null)     // {state, busy, error} of the service session
async function loadPlugins() {
  try {
    plugins.value = await api.get('/api/plugins')
    primePluginIcons(plugins.value)   // the rows and their icons ride one answer
  } catch { plugins.value = [] }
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
      cfg.value = { fields: configFields(schema, cur), busy: false, error: '' }
    } catch {
      cfg.value = { fields: {}, busy: false, error: t('sourcesHub.cfgNoAccess') }
    }
  }
  if (p.router) {
    // convention: a plugin with its own router that exposes <router>/status offers
    // the session button on its source detail page (<router>/login when clicked);
    // `login: false` in the status means the plugin has no session and the
    // whole section stays hidden (docs/plugins.md)
    try {
      const st = await api.get(`${p.router}/status`)
      if (loginSupported(st)) login.value = { state: st, busy: false, error: '' }
      watchFlow(p)   // a flow left in flight (collapsed mid-code) keeps polling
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
    if (r && (r.logged || r.awaiting_code)) {
      // two-beat doors (Disney+): the POST starts the flow; awaiting_code
      // means the browser waits on a mailed one-time code (see PluginConfigView)
      login.value.state = r
      if (r.logged) toast(t('sourcesHub.loginOk'))
    } else {
      login.value.state = { ...(login.value.state || {}), logged: true, user: r.user }
      toast(t('sourcesHub.loginOk'))
    }
    watchFlow(p)
  } catch (e) {
    login.value.error = e.message || String(e)
    try { login.value.state = await api.get(`${p.router}/status`) } catch { /* the error is enough */ }
    watchFlow(p)
  } finally {
    login.value.busy = false
  }
}

// the one-time code the human read from the mail (Disney+'s beat)
const codeValue = ref('')
async function sendCode(p) {
  const c = (codeValue.value || '').trim()
  if (!c) return
  login.value.busy = true
  login.value.error = ''
  try {
    login.value.state = await api.post(`${p.router}/login/code`, { code: c })
    codeValue.value = ''
    if (login.value.state.logged) toast(t('sourcesHub.loginOk'))
  } catch (e) {
    login.value.error = e.message || String(e)
  } finally {
    login.value.busy = false
  }
}

// Device-flow pairing (va-yt, va-3cat): while the code is on screen the
// plugin's /status answers pending+code; poll until the flow lands so the
// row flips to «logged in» without a manual refresh (see PluginConfigView).
// The same poll carries Disney+'s awaiting_code beat to its end.
let flowTimer = null
let flowVis = null
function watchFlow(p) {
  clearInterval(flowTimer)
  if (flowVis) { document.removeEventListener('visibilitychange', flowVis); flowVis = null }
  if (!login.value || !(flowPending(login.value.state)
                        || login.value.state?.awaiting_code)) return
  const tick = async () => {
    try {
      const s = await api.get(`${p.router}/status`)
      if (!login.value) return
      login.value.state = s
      if (s.logged) {
        clearInterval(flowTimer)
        if (flowVis) document.removeEventListener('visibilitychange', flowVis)
        login.value.error = ''
        toast(t('sourcesHub.loginOk'))
      } else if (!flowPending(s) && !s.awaiting_code) {
        clearInterval(flowTimer)
        if (flowVis) document.removeEventListener('visibilitychange', flowVis)
      }
    } catch { /* transient: the next tick tries again */ }
  }
  flowTimer = setInterval(tick, 3000)
  // mobile browsers freeze intervals on background tabs (see PluginConfigView)
  flowVis = () => { if (!document.hidden) tick() }
  document.addEventListener('visibilitychange', flowVis)
}
const enabled = (p) => p.state !== 'disabled'
// Plugins that declared they aren't a navigable source (manifest
// capabilities.browse: false — YouTube is searched, not browsed): they have
// no business in the «add source» popup. The declaration rules, never a
// hardcoded name; the sources list itself (kind=plugin in /api/browse) is
// already filtered server-side by the same rule.
const pickerPlugins = computed(() => navigablePlugins(plugins.value))
function expandFromGrid(p) {
  view.value = 'list'
  localStorage.setItem('vass-sources-view', 'list')
  if (expanded.value !== p.id) toggleExpand(p)
}
const shownPlugins = computed(() => {
  const s = q.value.trim().toLowerCase()
  return s ? plugins.value.filter((p) => (p.name || '').toLowerCase().includes(s)) : plugins.value
})

// Plex always first, like in MA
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

// the toolbar is deterministic: this view sets the refs the hook doesn't use
toolbarMenu.value = null
toolbarCrumb.value = ''
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.sources.title') }]
onMounted(loadPh)
phTimer = setInterval(loadPh, 10000)
onUnmounted(() => { clearInterval(phTimer); clearInterval(flowTimer); if (flowVis) document.removeEventListener('visibilitychange', flowVis) })

async function load() { sources.value = await api.get('/api/sources') }
onMounted(load)
onMounted(loadPlugins)

// click on the row → configure the source (like MA); Plex has its own subpage
function open(s) {
  if (s.kind === 'plex') router.push('/settings/sources/plex')
  else router.push(`/settings/sources/${s.id}`)
}
// "Open" from the menu → browse the content in Browse
function browse(s) {
  if (s.kind === 'plex') router.push('/browse')
  else if (s.kind === 'dispatcharr') router.push(`/browse/darr/${s.id}`)
  else router.push(`/browse/fs/${s.id}`)
}

// --- add: type selector → form ---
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
// --- server folder browser (Path field of local sources) ---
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
    // freshly added file source: what does it hold? (shows/movies) to know
    // which library to send it to
    if (['local', 'nfs', 'cifs'].includes(f.kind)) startScan(created.id, created.name)
    else toast(t('sourcesHub.added'))
  } catch (e) {
    f.error = e.message || String(e)
  } finally {
    f.busy = false
  }
}

// --- post-add content scan ---
const scanDlg = ref(false)
const scanBusy = ref(false)
const scanRes = ref(null)
const scanErr = ref('')
const scanSrc = ref(null)   // {id, name} of the scanned source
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

// clear verdict (all shows or all movies): create the library at the root
// without having to go through the source detail page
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

// --- removal ---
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

    <!-- subtitle preheat: global state + manual control -->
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

    <!-- search + add (like MA) -->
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

    <!-- ============ list view ============ -->
    <div v-if="view === 'list'" class="rows">
      <div v-for="s in shown" :key="`${s.kind}-${s.id}`" class="src-row"
           @click="open(s)">
        <v-avatar color="surface-variant" size="40" :style="{ background: 'transparent' }">
          <SourceIcon :source="s.kind" :name="s.name" :size="26" />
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

      <!-- plugins: ONE row per plugin; when expanded, its providers with
           their switch, the manifest config and the service session -->
      <template v-for="p in shownPlugins" :key="`plug-${p.id}`">
        <div class="src-row" @click="toggleExpand(p)">
          <v-avatar color="surface-variant" size="40" :style="{ background: 'transparent' }">
            <SourceIcon source="plugin" :name="p.name" :plugin-id="p.id" :size="26" />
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
            <SourceIcon source="plugin" :name="p.name" :plugin-id="p.id" :size="16"
                        class="mr-2"
                        :style="{ opacity: pr.enabled && enabled(p) ? 1 : 0.38 }" />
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

          <!-- config declared in the manifest: generic form -->
          <template v-if="(p.config_schema || []).length && cfg">
            <v-divider class="my-2" />
            <div v-if="cfg.error && !Object.keys(cfg.fields).length"
                 class="text-caption text-medium-emphasis py-1">{{ cfg.error }}</div>
            <template v-else>
              <template v-for="f in p.config_schema" :key="f.key">
                <v-switch v-if="f.type === 'bool'" v-model="cfg.fields[f.key]"
                          :label="f.label || f.key" :hint="f.help"
                          persistent-hint color="primary" density="compact" class="mb-3" />
                <v-text-field v-else v-model="cfg.fields[f.key]"
                              :label="f.label || f.key"
                              :type="f.type === 'password' ? 'password' : 'text'"
                              :hint="f.help" :required="f.required"
                              persistent-hint variant="outlined" density="compact"
                              class="mb-3" />
              </template>
              <div v-if="cfg.error" class="text-caption text-error mb-2">{{ cfg.error }}</div>
              <v-btn size="small" color="primary" variant="flat" :loading="cfg.busy"
                     prepend-icon="mdi-content-save-outline" @click.stop="saveCfg(p)">
                {{ t('common.save') }}
              </v-btn>
            </template>
          </template>

          <!-- session on the plugin's service (convention <router>/login) -->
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
                <template v-if="flowPending(login.state)">
                  · {{ t('sourcesHub.loginFlowCode', { code: login.state.code, url: login.state.url }) }}
                </template>
              </span>
              <v-spacer />
              <v-btn size="small" variant="tonal" :loading="login.busy"
                     prepend-icon="mdi-login" @click.stop="doLogin(p)">
                {{ t('sourcesHub.pluginLogin') }}
              </v-btn>
            </div>
            <!-- the two-beat door: disney+ emailed the code, the human
                 types it here (see PluginConfigView) -->
            <div v-if="login.state?.awaiting_code" class="mt-2">
              <div class="text-body-2">{{ t('sourcesHub.loginCodeSent') }}</div>
              <div class="d-flex align-center flex-wrap mt-2" style="gap: 10px">
                <v-text-field v-model="codeValue" density="compact" variant="outlined"
                              hide-details :label="t('sourcesHub.loginCodeAsk')"
                              inputmode="numeric" maxlength="8"
                              style="max-width: 200px" @keyup.enter="sendCode(p)" />
                <v-btn size="small" color="primary" variant="flat" :loading="login.busy"
                       prepend-icon="mdi-send" @click.stop="sendCode(p)">
                  {{ t('sourcesHub.loginCodeSend') }}
                </v-btn>
              </div>
            </div>
            <div class="text-caption text-medium-emphasis mt-1">
              {{ t('sourcesHub.pluginLoginHint') }}
            </div>
          </template>
        </div>
      </template>
    </div>

    <!-- ============ card view ============ -->
    <div v-else class="src-grid">
      <v-card v-for="s in shown" :key="`${s.kind}-${s.id}`" class="src-card"
             variant="flat" @click="open(s)">
        <div class="d-flex align-center" style="gap: 14px">
          <v-avatar color="surface-variant" size="44">
            <SourceIcon :source="s.kind" :name="s.name" :size="22" />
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
            <SourceIcon source="plugin" :name="p.name" :plugin-id="p.id" :size="22" />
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

    <!-- source type selector -->
    <v-dialog v-model="picker" max-width="420">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ t('sourcesHub.add') }}</v-card-title>
        <v-list variant="flat" color="transparent" density="compact" class="py-0">
          <template v-for="kind in Object.keys(ICONS)" :key="kind">
            <v-list-item v-if="kind !== 'plugin'"
                         :disabled="kind === 'plex'" @click="openForm(kind)">
              <template #prepend>
                <SourceIcon :source="kind" :size="20" />
              </template>
              <v-list-item-title>{{ t(`sourcesHub.kinds.${kind}`) }}</v-list-item-title>
              <v-list-item-subtitle>{{ t(`sourcesHub.kindDesc.${kind}`) }}</v-list-item-subtitle>
            </v-list-item>
          </template>
        </v-list>
        <!-- installed plugins: they aren't "added", they're switched on. The switch
             is the same enable/disable as on the Plugins page. Plugins that
             declared they aren't navigable sources don't ride here. -->
        <template v-if="pickerPlugins.length">
          <v-divider class="my-1" />
          <div class="text-caption text-medium-emphasis px-4 pt-1 pb-1">
            {{ t('sourcesHub.pluginsSection') }}
          </div>
          <v-list variant="flat" color="transparent" density="compact" class="py-0">
            <v-list-item v-for="p in pickerPlugins" :key="p.id">
              <template #prepend>
                <SourceIcon source="plugin" :name="p.name" :plugin-id="p.id" :size="20" />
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

    <!-- add form -->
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

    <!-- server folder browser (Path field) -->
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

    <!-- content scan after the add -->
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
          <!-- clear verdict: create the library in one go -->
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

    <!-- removal confirmation -->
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
/* MA-style rows: icon + title + sub + three dots */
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
/* expanded plugin body: providers, config and session */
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
