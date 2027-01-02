<script setup>
// The configuration page of ONE installed plugin (Ajustes → Plugins → plugin):
// the generic form the manifest declares (config_schema), the session on the
// plugin's own service (the <router>/login + <router>/status convention), the
// per-provider switches and the plugin's own enable/disable. Everything the
// «plugin configuration» used to be, gathered per plugin instead of crammed
// into the sources hub. The guardrails are the backend's: a plugin without a
// schema has nothing to edit here, and reading the config needs admin.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'
import { primePluginIcons } from '../lib/plugins'
import { configFields, loginSupported, flowPending } from '../lib/plugincfg'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const pluginId = computed(() => String(route.params.pluginId || ''))

const plugin = ref(null)
const missing = ref(false)
const isAdmin = ref(false)
const busy = ref(false)

const cfg = ref(null)     // {fields, busy, error} of the generic form
const login = ref(null)   // {state, busy, error} of the service session

const stateColor = { ok: 'success', degraded: 'warning',
                     failed: 'error', disabled: 'grey' }

function toast(msg) {
  window.dispatchEvent(new CustomEvent('vass:toast', { detail: msg }))
}

async function load() {
  busy.value = true
  try {
    const list = await api.get('/api/plugins')
    primePluginIcons(list)
    plugin.value = list.find((p) => p.id === pluginId.value) || null
    missing.value = !plugin.value
    if (plugin.value) {
      crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                      { title: t('settings.plugins.title'), to: '/settings/plugins' },
                      { title: plugin.value.name }]
      await loadExtras()
    }
  } catch {
    missing.value = true
  } finally { busy.value = false }
}

// config form + service session: both need what the plugin declares, and the
// config read is admin-only (403 says so in the open, no silent emptiness)
async function loadExtras() {
  const p = plugin.value
  cfg.value = null
  login.value = null
  if ((p.config_schema || []).length) {
    try {
      const cur = await api.get(`/api/plugins/${p.id}/config`)
      cfg.value = { fields: configFields(p.config_schema, cur), busy: false, error: '' }
    } catch {
      cfg.value = { fields: {}, busy: false, error: t('sourcesHub.cfgNoAccess') }
    }
  }
  if (p.router) {
    try {
      // convention: <router>/status answers, and `login: false` in it means
      // the plugin has no session — the whole section stays hidden
      const st = await api.get(`${p.router}/status`)
      if (loginSupported(st)) login.value = { state: st, busy: false, error: '' }
      watchFlow()   // a flow left in flight (navigated away mid-code) keeps polling
    } catch { login.value = null }
  }
}
onMounted(async () => {
  const me = await api.get('/api/auth/me').catch(() => null)
  isAdmin.value = me?.role === 'admin'
  await load()
})

async function saveCfg() {
  cfg.value.busy = true
  cfg.value.error = ''
  try {
    await api.put(`/api/plugins/${plugin.value.id}/config`,
                  { patch: { ...cfg.value.fields } })
    toast(t('sourcesHub.cfgSaved'))
  } catch (e) {
    cfg.value.error = e.message || String(e)
  } finally {
    cfg.value.busy = false
  }
}

async function doLogin() {
  login.value.busy = true
  login.value.error = ''
  try {
    const r = await api.post(`${plugin.value.router}/login`)
    if (r && (r.logged || r.awaiting_code)) {
      // the two-beat doors (Disney+): the login POST only starts the flow —
      // awaiting_code means the browser waits on a one-time code the human
      // must read from their mail and type below
      login.value.state = r
      if (r.logged) toast(t('sourcesHub.loginOk'))
    } else {
      login.value.state = { ...(login.value.state || {}), logged: true, user: r.user }
      toast(t('sourcesHub.loginOk'))
    }
    watchFlow()
  } catch (e) {
    login.value.error = e.message || String(e)
    try { login.value.state = await api.get(`${plugin.value.router}/status`) }
    catch { /* the error is enough */ }
    watchFlow()
  } finally {
    login.value.busy = false
  }
}

// the one-time code the human read from the mail (Disney+'s beat)
const codeValue = ref('')
async function sendCode() {
  const c = (codeValue.value || '').trim()
  if (!c) return
  login.value.busy = true
  login.value.error = ''
  try {
    login.value.state = await api.post(`${plugin.value.router}/login/code`,
                                       { code: c })
    codeValue.value = ''
    if (login.value.state.logged) toast(t('sourcesHub.loginOk'))
  } catch (e) {
    login.value.error = e.message || String(e)
  } finally {
    login.value.busy = false
  }
}

// Device-flow pairing (va-yt, va-3cat): the code went to the screen and the
// user is typing it on their phone. Poll the plugin's /status until the flow
// lands — the page flips to «logged in» by itself, no manual refresh — and
// stop on any terminal state (expired, denied: the error line says why).
// The same poll carries Disney+'s beat: while awaiting_code the page waits
// for the typed mail-code, and flips when the browser lands on /profiles.
let flowTimer = null
let flowVis = null
function watchFlow() {
  clearInterval(flowTimer)
  if (flowVis) { document.removeEventListener('visibilitychange', flowVis); flowVis = null }
  if (!login.value || !(flowPending(login.value.state)
                        || login.value.state?.awaiting_code)) return
  const tick = async () => {
    try {
      const s = await api.get(`${plugin.value.router}/status`)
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
  // mobile browsers freeze intervals on background tabs: when the owner
  // returns from the login-tv tab, poll at once, no waiting for the timer
  flowVis = () => { if (!document.hidden) tick() }
  document.addEventListener('visibilitychange', flowVis)
}
onUnmounted(() => {
  clearInterval(flowTimer)
  if (flowVis) document.removeEventListener('visibilitychange', flowVis)
})

async function togglePlugin() {
  const p = plugin.value
  const on = p.state === 'disabled' || p.state === 'failed'
  try {
    const r = await api.post(`/api/plugins/${p.id}/${on ? 'enable' : 'disable'}`)
    plugin.value = { ...p, ...r }
  } catch (e) { toast(e.message || String(e)) }
}

async function toggleProvider(pr) {
  try {
    await api.post(`/api/plugins/${plugin.value.id}/providers/${pr.id}/`
                   + `${pr.enabled ? 'disable' : 'enable'}`)
    pr.enabled = !pr.enabled
  } catch (e) { toast(e.message || String(e)) }
}
</script>

<template>
  <v-progress-linear v-if="busy && !plugin" indeterminate color="primary" />

  <div v-if="missing && !busy" class="text-body-2 text-medium-emphasis mt-8 text-center">
    {{ t('plugins.config.missing') }}
    <div class="mt-3">
      <v-btn size="small" variant="tonal" color="primary"
             @click="router.push('/settings/plugins')">
        {{ t('settings.plugins.title') }}
      </v-btn>
    </div>
  </div>

  <div v-else-if="plugin" class="d-flex flex-column ga-4 mx-auto" style="max-width: 900px">

    <!-- who is this: face, state, and the plugin's own switch -->
    <SectionCard icon="mdi-puzzle-outline" color="#7e57c2"
                 :title="`${plugin.name} · v${plugin.version}`"
                 :desc="plugin.description">
      <template #actions>
        <v-chip size="small" variant="tonal" :color="stateColor[plugin.state]">
          {{ t(`plugins.state.${plugin.state}`) }}
        </v-chip>
        <v-btn v-if="isAdmin" size="small" class="ms-2"
               :variant="plugin.state === 'disabled' ? 'flat' : 'tonal'"
               :color="plugin.state === 'disabled' ? 'primary'
                       : plugin.state === 'failed' ? 'warning' : undefined"
               @click="togglePlugin">
          {{ plugin.state === 'disabled' ? t('plugins.enable')
             : plugin.state === 'failed' ? t('plugins.retry')
             : t('plugins.disable') }}
        </v-btn>
      </template>
      <div v-if="plugin.error" class="text-body-2 text-error">{{ plugin.error }}</div>
      <div v-if="plugin.documentation" class="text-caption">
        <a :href="plugin.documentation" target="_blank" rel="noopener">
          {{ t('plugins.config.docs') }}
        </a>
      </div>
    </SectionCard>

    <!-- providers with their own switch (off: not in Browse/Search/TV) -->
    <SectionCard v-if="(plugin.providers_detail || []).length"
                 icon="mdi-layers-outline" color="#2979ff"
                 :title="t('plugins.providers')">
      <v-list density="compact" class="mx-n6 my-n2">
        <v-list-item v-for="pr in plugin.providers_detail" :key="pr.id">
          <v-list-item-title>{{ pr.title }}</v-list-item-title>
          <v-list-item-subtitle v-if="pr.media || pr.browsable">
            <template v-if="pr.media">{{ pr.media }}</template>
            <template v-if="pr.browsable"> · {{ t('plugins.config.browsable') }}</template>
          </v-list-item-subtitle>
          <template v-if="isAdmin" #append>
            <v-switch hide-details density="compact" inset color="primary" class="mt-0"
                      :model-value="pr.enabled" :disabled="plugin.state === 'disabled'"
                      :title="t('sourcesHub.pluginToggle')"
                      @update:model-value="toggleProvider(pr)" />
          </template>
        </v-list-item>
      </v-list>
    </SectionCard>

    <!-- the generic form the manifest declares -->
    <SectionCard v-if="(plugin.config_schema || []).length || cfg"
                 icon="mdi-cog-outline" color="#00bfa5"
                 :title="t('plugins.config.form')">
      <div v-if="cfg?.error && !Object.keys(cfg.fields).length"
           class="text-body-2 text-medium-emphasis">{{ cfg.error }}</div>
      <template v-else-if="cfg">
        <template v-for="f in plugin.config_schema" :key="f.key">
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
               prepend-icon="mdi-content-save-outline" @click="saveCfg">
          {{ t('common.save') }}
        </v-btn>
      </template>
      <div v-else class="text-body-2 text-medium-emphasis">
        {{ t('plugins.config.noSchema') }}
      </div>
    </SectionCard>

    <!-- session on the plugin's service (<router>/login + <router>/status) -->
    <SectionCard v-if="login" icon="mdi-account-circle-outline" color="#43a047"
                 :title="t('sourcesHub.pluginLogin')">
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
               prepend-icon="mdi-login" @click="doLogin">
          {{ t('sourcesHub.pluginLogin') }}
        </v-btn>
      </div>
      <!-- the two-beat door: disney+ emailed the code, the human types it
           here and the waiting browser types it there (owner, 2-ene) -->
      <div v-if="login.state?.awaiting_code" class="mt-2">
        <div class="text-body-2">{{ t('sourcesHub.loginCodeSent') }}</div>
        <div class="d-flex align-center flex-wrap mt-2" style="gap: 10px">
          <v-text-field v-model="codeValue" density="compact" variant="outlined"
                        hide-details :label="t('sourcesHub.loginCodeAsk')"
                        inputmode="numeric" maxlength="8"
                        style="max-width: 200px" @keyup.enter="sendCode" />
          <v-btn size="small" color="primary" variant="flat" :loading="login.busy"
                 prepend-icon="mdi-send" @click="sendCode">
            {{ t('sourcesHub.loginCodeSend') }}
          </v-btn>
        </div>
      </div>
      <div class="text-caption text-medium-emphasis mt-1">
        {{ t('sourcesHub.pluginLoginHint') }}
      </div>
    </SectionCard>
  </div>
</template>
