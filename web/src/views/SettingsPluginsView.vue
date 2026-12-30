<script setup>
// Ajustes → Plugins: the management page that used to live in the Plugins tab
// (the tab is now a hub of what the plugins offer). Installed plugins with
// their state and switch, a door to each one's configuration page, and the
// remote catalog (marketplace) to install/update/uninstall.
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'
import { primePluginIcons } from '../lib/plugins'

const { t } = useI18n()
const router = useRouter()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.plugins.title') }]

const plugins = ref([])
const isAdmin = ref(false)
const busy = ref('')

const stateColor = { ok: 'success', degraded: 'warning',
                     failed: 'error', disabled: 'grey' }

function toast(msg) {
  window.dispatchEvent(new CustomEvent('vass:toast', { detail: msg }))
}

async function refresh() {
  plugins.value = await api.get('/api/plugins').catch(() => [])
  primePluginIcons(plugins.value)   // the cards and their icons ride one answer
}
onMounted(async () => {
  await refresh()
  refreshCat()
  const me = await api.get('/api/auth/me').catch(() => null)
  isAdmin.value = me?.role === 'admin'
})
async function toggle(p) {
  busy.value = p.id
  const on = p.state === 'disabled' || p.state === 'failed'
  try {
    await api.post(`/api/plugins/${p.id}/${on ? 'enable' : 'disable'}`)
    await refresh()
  } catch (e) {
    toast(e.message || String(e))
  } finally { busy.value = '' }
}

// ---- remote catalog (marketplace in the style of Music Assistant) ---------
const cat = ref(null)          // {ok, error, url, plugins[], config{}}
const catBusy = ref('')
const catSearch = ref('')
const catStage = ref('')
const showCatCfg = ref(false)
const catUrl = ref('')
const catEnabled = ref(true)
const savingCat = ref(false)

const stageColor = { alpha: 'deep-purple', beta: 'teal',
                     experimental: 'orange', stable: 'success' }
// the row's face: the icon the catalog entry declares (the plugin's own
// square art, an absolute URL), else the installed plugin's endpoint icon;
// the puzzle stays for catalogs that ship none — never a brand the core knows
const catBroken = ref({})
const catIcon = (p) => p.icon
  || (plugins.value.find((x) => x.id === p.domain) || {}).icon || ''
const catStages = computed(() =>
  [...new Set((cat.value?.plugins || []).map((p) => p.stage).filter(Boolean))])
const catFiltered = computed(() => {
  const q = catSearch.value.trim().toLowerCase()
  return (cat.value?.plugins || []).filter((p) =>
    (!catStage.value || p.stage === catStage.value)
    && (!q || `${p.name} ${p.description}`.toLowerCase().includes(q)))
})

async function refreshCat(force = false) {
  cat.value = await api.get('/api/plugins/marketplace'
                            + (force ? '?refresh=1' : '')).catch(() => null)
  if (cat.value) {
    catUrl.value = cat.value.config.url
    catEnabled.value = cat.value.config.enabled
  }
}
async function catAction(action, p) {
  catBusy.value = p.domain
  try {
    const r = await api.post(`/api/plugins/marketplace/${action}`, { domain: p.domain })
    await Promise.all([refreshCat(true), refresh()])
    // a rejected icon doesn't stop the install: the plugin lives with the
    // neutral glyph and the reason is told, not hidden
    toast(r?.plugin?.icon_error || t(`plugins.catalog.did.${action}`))
  } catch (e) {
    toast(e.message || String(e))
  } finally { catBusy.value = '' }
}
// uninstall asks: the package goes for sure, the stored data is the admin's
// call — credentials and settings survive unless they're explicitly purged
const uninstalling = ref(null)   // catalog entry awaiting confirmation
const purgeData = ref(false)
async function confirmUninstall() {
  const p = uninstalling.value
  if (!p) return
  uninstalling.value = null
  catBusy.value = p.domain
  try {
    const r = await api.post('/api/plugins/marketplace/uninstall',
                             { domain: p.domain, purge: purgeData.value })
    await Promise.all([refreshCat(true), refresh()])
    toast(r?.purged?.length
      ? t('plugins.catalog.did.uninstallPurged', { items: r.purged.join(', ') })
      : t('plugins.catalog.did.uninstall'))
  } catch (e) {
    toast(e.message || String(e))
  } finally { catBusy.value = '' }
}
async function saveCat() {
  savingCat.value = true
  try {
    await api.put('/api/plugins/marketplace',
                  { url: catUrl.value.trim(), enabled: catEnabled.value })
    showCatCfg.value = false
    await refreshCat(true)
  } catch (e) {
    toast(e.message || String(e))
  } finally { savingCat.value = false }
}
</script>

<template>
  <div class="d-flex flex-column ga-4 mx-auto" style="max-width: 900px">

    <SectionCard icon="mdi-puzzle-outline" color="#7e57c2"
                 :title="t('plugins.title')" :desc="t('plugins.subtitle')">
      <template #actions>
        <v-btn icon="mdi-refresh" size="small" variant="text"
               :title="t('plugins.refresh')" @click="refresh" />
      </template>

      <v-list v-if="plugins.length" lines="two" density="comfortable"
              class="mx-n6 my-n2">
        <v-list-item v-for="p in plugins" :key="p.id"
                     @click="router.push(`/settings/plugins/${p.id}`)">
          <template #prepend>
            <v-avatar color="grey-darken-2" rounded="lg" size="40">
              <!-- the plugin's own square icon when its manifest ships one
                   (GET /api/plugins/{id}/icon); the puzzle is the fallback -->
              <img v-if="p.icon" :src="p.icon" :alt="p.name" :title="p.name"
                   @error="p.icon = ''" />
              <v-icon v-else size="22">mdi-puzzle-outline</v-icon>
            </v-avatar>
          </template>

          <v-list-item-title>
            {{ p.name }}
            <span class="text-caption text-medium-emphasis">v{{ p.version }}</span>
            <v-chip size="x-small" variant="tonal" class="ml-1"
                    :color="stateColor[p.state]">
              {{ t(`plugins.state.${p.state}`) }}
            </v-chip>
            <v-chip v-if="p.stage && p.stage !== 'stable'" size="x-small"
                    variant="outlined" class="ml-1">{{ p.stage }}</v-chip>
          </v-list-item-title>

          <v-list-item-subtitle style="white-space: normal">
            {{ p.description }}
            <template v-if="p.providers.length">
              <br><span class="text-medium-emphasis">{{ t('plugins.providers') }}:</span>
              {{ p.providers.join(', ') }}
            </template>
            <template v-if="p.error">
              <br><span class="text-error">{{ p.error }}</span>
            </template>
          </v-list-item-subtitle>

          <template #append>
            <!-- the row opens the plugin's configuration page; the switch is
                 there too, this is just the fast lane -->
            <div class="d-flex align-center ga-1">
              <v-btn size="small" variant="tonal" prepend-icon="mdi-cog-outline"
                     :title="t('plugins.openConfig')">
                {{ t('plugins.openConfig') }}
              </v-btn>
              <template v-if="isAdmin">
                <v-btn v-if="p.state === 'disabled'" size="small" variant="flat"
                       color="primary" :loading="busy === p.id"
                       @click.stop="toggle(p)">
                  {{ t('plugins.enable') }}
                </v-btn>
                <v-btn v-else-if="p.state === 'failed'" size="small" variant="flat"
                       color="warning" :loading="busy === p.id"
                       @click.stop="toggle(p)">
                  {{ t('plugins.retry') }}
                </v-btn>
                <v-btn v-else size="small" variant="tonal"
                       :loading="busy === p.id" @click.stop="toggle(p)">
                  {{ t('plugins.disable') }}
                </v-btn>
                <!-- uninstall lives where the installed live (only for what
                     VA itself installed): same asking dialog as the catalog -->
                <v-btn v-if="p.marketplace" icon="mdi-delete-outline" size="small"
                       variant="text" :title="t('plugins.catalog.uninstall')"
                       :loading="catBusy === p.id"
                       @click.stop="uninstalling = { domain: p.id, name: p.name };
                                     purgeData = false" />
              </template>
            </div>
          </template>
        </v-list-item>
      </v-list>

      <div v-else class="text-body-2 text-medium-emphasis py-2">
        {{ t('plugins.empty') }}
        <code>pip install &lt;plugin&gt;</code>
      </div>
    </SectionCard>

    <!-- remote catalog (marketplace) -->
    <SectionCard icon="mdi-storefront-outline" color="#26a69a"
                 :title="t('plugins.catalog.title')" :desc="cat?.url || ''">
      <template #actions>
        <v-btn icon="mdi-cog-outline" size="small" variant="text"
               :title="t('plugins.catalog.config')" @click="showCatCfg = true" />
        <v-btn icon="mdi-refresh" size="small" variant="text"
               :title="t('plugins.refresh')" @click="refreshCat(true)" />
      </template>

      <v-alert v-if="cat?.disabled" type="info" density="compact"
               class="mb-2">{{ t('plugins.catalog.disabled') }}</v-alert>
      <v-alert v-else-if="cat && !cat.ok && cat.error" type="warning"
               density="compact" class="mb-2">
        {{ t('plugins.catalog.error') }}: {{ cat.error }}
      </v-alert>

      <template v-if="cat && !cat.disabled">
        <div class="d-flex ga-2 align-center mb-1 flex-wrap">
          <v-text-field v-model="catSearch" density="compact" variant="outlined"
                        prepend-inner-icon="mdi-magnify" hide-details
                        :placeholder="t('plugins.catalog.search')"
                        style="max-width: 320px; flex: 1" />
          <v-chip v-if="catStage" closable size="small" color="teal"
                  variant="tonal" @click:close="catStage = ''">
            {{ catStage }}
          </v-chip>
          <v-chip v-for="s in catStages" v-else :key="s" size="small"
                  variant="outlined" :color="stageColor[s] || 'grey'"
                  @click="catStage = s">{{ s }}</v-chip>
        </div>

        <v-list v-if="catFiltered.length" lines="two" density="comfortable"
                class="mx-n6 my-n2">
          <v-list-item v-for="p in catFiltered" :key="p.domain">
            <template #prepend>
              <v-avatar color="grey-darken-2" rounded="lg" size="40">
                <img v-if="catIcon(p) && !catBroken[p.domain]" :src="catIcon(p)"
                     :alt="p.name" :title="p.name"
                     @error="catBroken[p.domain] = true" />
                <v-icon v-else size="22">
                  {{ p.installed ? 'mdi-puzzle' : 'mdi-puzzle-outline' }}
                </v-icon>
              </v-avatar>
            </template>
            <v-list-item-title>
              {{ p.name }}
              <span class="text-caption text-medium-emphasis">v{{ p.version }}</span>
              <v-chip v-if="p.stage" size="x-small" variant="outlined"
                      class="ml-1" :color="stageColor[p.stage] || 'grey'">
                {{ p.stage }}
              </v-chip>
              <v-chip v-if="p.installed" size="x-small" variant="tonal"
                      color="success" class="ml-1">
                <v-icon start size="13">mdi-check</v-icon>{{ t('plugins.catalog.installed') }}
              </v-chip>
            </v-list-item-title>
            <v-list-item-subtitle style="white-space: normal">
              {{ p.description }}
            </v-list-item-subtitle>
            <template v-if="isAdmin" #append>
              <div class="d-flex align-center ga-1">
                <v-btn v-if="!p.installed" size="small" variant="flat"
                       color="teal" :loading="catBusy === p.domain"
                       @click="catAction('install', p)">
                  {{ t('plugins.catalog.install') }}
                </v-btn>
                <template v-else>
                  <v-btn v-if="p.update_available" size="small" variant="flat"
                         color="teal" :loading="catBusy === p.domain"
                         @click="catAction('update', p)">
                    {{ t('plugins.catalog.update') }}
                  </v-btn>
                  <v-btn icon="mdi-delete-outline" size="small" variant="text"
                         :title="t('plugins.catalog.uninstall')"
                         :loading="catBusy === p.domain"
                         @click="uninstalling = p; purgeData = false" />
                </template>
              </div>
            </template>
          </v-list-item>
        </v-list>
        <div v-else-if="!cat?.plugins?.length"
             class="text-body-2 text-medium-emphasis py-2">
          {{ t('plugins.catalog.empty') }}
        </div>
      </template>
    </SectionCard>

    <!-- catalog config: URL and toggle -->
    <v-dialog v-model="showCatCfg" max-width="560">
      <v-card variant="flat" class="vass-card">
        <v-card-title>{{ t('plugins.catalog.config') }}</v-card-title>
        <v-card-text>
          <v-switch v-model="catEnabled" color="teal" density="compact" hide-details
                    :label="t('plugins.catalog.enabled')" class="mb-4 mt-n2" />
          <v-text-field v-model="catUrl" density="compact" variant="outlined"
                        :label="t('plugins.catalog.url')"
                        :hint="t('plugins.catalog.urlHint')" persistent-hint />
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="showCatCfg = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="teal" variant="flat" :loading="savingCat" @click="saveCat">
            {{ t('common.save') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <v-dialog v-model="uninstalling" max-width="520">
      <v-card variant="flat" class="vass-card">
        <v-card-title>
          {{ t('plugins.catalog.uninstallTitle', { name: uninstalling?.name || '' }) }}
        </v-card-title>
        <v-card-text>
          <p class="text-body-2 mb-3">{{ t('plugins.catalog.uninstallBody') }}</p>
          <v-checkbox v-model="purgeData" color="error" density="compact" hide-details
                      :label="t('plugins.catalog.purgeData')" />
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="uninstalling = null">{{ t('common.cancel') }}</v-btn>
          <v-btn color="error" variant="flat" @click="confirmUninstall">
            {{ t('plugins.catalog.uninstall') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
/* a plugin's own icon fills the avatar square */
.v-avatar img {
  width: 100%; height: 100%; object-fit: cover; border-radius: inherit;
}
</style>
