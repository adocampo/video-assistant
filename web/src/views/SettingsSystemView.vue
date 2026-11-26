<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { gsettings, loadSettings, saveSettings } from '../lib/settings'

const { t } = useI18n()
const sys = ref(null)
const health = ref(null)
const pgs = ref(false)
const pgsBusy = ref(false)
const gsync = ref(true)
const tmdb = ref('')
const tmdbOrig = ref('')
const tmdbBusy = ref(false)
const tmdbSaved = ref(false)
const tmdbShow = ref(false)
const tmdbDirty = computed(() => tmdb.value.trim() !== tmdbOrig.value)
watch(tmdb, () => { tmdbSaved.value = false })
const epgDays = ref(30)
const epgDaysOrig = ref(30)
const epgDaysBusy = ref(false)
const epgDaysSaved = ref(false)
const epgDaysDirty = computed(() => epgDays.value !== epgDaysOrig.value)
watch(epgDays, () => { epgDaysSaved.value = false })
const epgMins = ref(30)
const epgMinsOrig = ref(30)
const epgMinsBusy = ref(false)
const epgMinsSaved = ref(false)
const epgMinsDirty = computed(() => epgMins.value !== epgMinsOrig.value)
watch(epgMins, () => { epgMinsSaved.value = false })
const movieDetail = ref('page')
const movieDetailBusy = ref(false)
// servicios externos: Seerr (pedir) y OMDb (valoraciones IMDb/RT)
const ext = ref({ seerrUrl: '', seerrApiKey: '', omdbApiKey: '' })
const extOrig = ref({ seerrUrl: '', seerrApiKey: '', omdbApiKey: '' })
const extBusy = ref(false)
const extSaved = ref(false)
const extDirty = computed(() =>
  Object.keys(ext.value).some((k) => ext.value[k] !== extOrig.value[k]))
watch(ext, () => { extSaved.value = false }, { deep: true })
// patrones del emparejador de títulos (Ajustes → Sistema)
const rx = ref({ partRegex: '', cutRegex: '', junkRegex: '' })
const rxOrig = ref({ partRegex: '', cutRegex: '', junkRegex: '' })
const rxBusy = ref(false)
const rxSaved = ref(false)
const rxErr = ref('')
const rxDflt = ref({ partRegex: '', cutRegex: '' })
const clrBusy = ref(false)
const rxDirty = computed(() =>
  Object.keys(rx.value).some((k) => rx.value[k] !== rxOrig.value[k]))
watch(rx, () => { rxSaved.value = false; rxErr.value = '' }, { deep: true })

onMounted(async () => {
  sys.value = await api.get('/api/system').catch(() => null)
  health.value = await api.get('/api/health').catch(() => null)
  await loadSettings()
  pgs.value = !!gsettings.value.pgsSubs
  gsync.value = gsettings.value.groupSync !== false
  tmdb.value = tmdbOrig.value = gsettings.value.tmdbApiKey || ''
  epgDays.value = epgDaysOrig.value = Number(gsettings.value.epgDays) || 30
  epgMins.value = epgMinsOrig.value = Number(gsettings.value.epgRefreshMins) || 30
  movieDetail.value = gsettings.value.movieDetail || 'page'
  rx.value = {
    partRegex: gsettings.value.partRegex || '',
    cutRegex: gsettings.value.cutRegex || '',
    junkRegex: gsettings.value.junkRegex || '',
  }
  ext.value = {
    seerrUrl: gsettings.value.seerrUrl || '',
    seerrApiKey: gsettings.value.seerrApiKey || '',
    omdbApiKey: gsettings.value.omdbApiKey || '',
  }
  extOrig.value = { ...ext.value }
  rxOrig.value = { ...rx.value }
  rxDflt.value = {
    partRegex: gsettings.value.partRegexDefault || '',
    cutRegex: gsettings.value.cutRegexDefault || '',
  }
})

async function saveMovieDetail(v) {
  movieDetailBusy.value = true
  try { await saveSettings({ movieDetail: v }) }
  catch { movieDetail.value = v === 'page' ? 'popup' : 'page' }   // no se guardó
  finally { movieDetailBusy.value = false }
}

async function togglePgs() {
  pgsBusy.value = true
  try { await saveSettings({ pgsSubs: pgs.value }) }
  catch { pgs.value = !pgs.value }          // no se guardó: revertir
  finally { pgsBusy.value = false }
}

async function toggleGsync() {
  pgsBusy.value = true
  try { await saveSettings({ groupSync: gsync.value }) }
  catch { gsync.value = !gsync.value }
  finally { pgsBusy.value = false }
}

async function saveTmdb() {
  tmdbBusy.value = true
  try {
    await saveSettings({ tmdbApiKey: tmdb.value.trim() })
    tmdbOrig.value = tmdb.value.trim()
    tmdbSaved.value = true
  } catch { /* gsettings no cambiada: el botón sigue activo */ }
  finally { tmdbBusy.value = false }
}

async function saveEpgDays() {
  epgDaysBusy.value = true
  try {
    const d = Math.min(365, Math.max(1, Number(epgDays.value) || 30))
    await saveSettings({ epgDays: d })
    epgDays.value = epgDaysOrig.value = d
    epgDaysSaved.value = true
  } catch { /* el botón sigue activo */ }
  finally { epgDaysBusy.value = false }
}

async function saveEpgMins() {
  epgMinsBusy.value = true
  try {
    const m = Math.min(1440, Math.max(5, Number(epgMins.value) || 30))
    await saveSettings({ epgRefreshMins: m })
    epgMins.value = epgMinsOrig.value = m
    epgMinsSaved.value = true
  } catch { /* el botón sigue activo */ }
  finally { epgMinsBusy.value = false }
}

async function saveRx() {
  rxBusy.value = true
  rxErr.value = ''
  try {
    await saveSettings({ ...rx.value })
    rxOrig.value = { ...rx.value }
    rxSaved.value = true
  } catch (e) { rxErr.value = e.message || String(e) }
  finally { rxBusy.value = false }
}

async function saveExt() {
  extBusy.value = true
  try {
    const e = { ...ext.value }
    e.seerrUrl = e.seerrUrl.trim().replace(/\/+$/, '')
    await saveSettings(e)
    extOrig.value = { ...e }
    ext.value = { ...e }
    extSaved.value = true
  } catch { /* el botón sigue activo */ }
  finally { extBusy.value = false }
}

async function clearMatchCache() {
  clrBusy.value = true
  try { await api.post('/api/settings/clear_match_cache', {}) }
  catch { /* sin drama: la próxima recarga lo intentará otra vez */ }
  finally { clrBusy.value = false }
}
</script>

<template>
  <div>
    <v-card v-if="sys" variant="outlined">
      <v-list lines="two">
        <v-list-item :title="t('system.version')" :subtitle="sys.version" />
        <v-list-item :title="t('system.python')" :subtitle="sys.python" />
        <v-list-item :title="t('system.dataDir')" :subtitle="sys.data_dir" />
        <v-list-item :title="t('system.subCache')" :subtitle="sys.subcache" />
        <v-list-item :title="t('system.maxSessions')" :subtitle="String(sys.max_sessions)" />
        <v-list-item :title="t('system.defaultMaxh')" :subtitle="sys.default_maxh + 'p'" />
        <v-list-item :title="t('system.bitrate')" :subtitle="sys.bitrate" />
        <v-list-item v-if="health" :title="t('transcode.gpu')"
                     :subtitle="health.gpu.nvenc ? health.gpu.note : t('transcode.cpu')" />
        <v-list-item v-if="health" :title="t('transcode.sessions')"
                     :subtitle="String(health.transcode_sessions)" />
      </v-list>
    </v-card>

    <!-- ajustes avanzados: quemado PGS y sincronía de grupos -->
    <v-card variant="outlined" class="mt-4">
      <v-list lines="two">
        <v-list-item :title="t('system.pgs')" :subtitle="t('system.pgsDesc')">
          <template #append>
            <v-switch v-model="pgs" color="primary" hide-details density="compact"
                      :loading="pgsBusy" @update:model-value="togglePgs" />
          </template>
        </v-list-item>
        <v-list-item :title="t('system.groupSync')" :subtitle="t('system.groupSyncDesc')">
          <template #append>
            <v-switch v-model="gsync" color="primary" hide-details density="compact"
                      :loading="pgsBusy" @update:model-value="toggleGsync" />
          </template>
        </v-list-item>
        <v-list-item :title="t('system.movieDetail')" :subtitle="t('system.movieDetailDesc')">
          <template #append>
            <v-select v-model="movieDetail" density="compact" variant="outlined"
                      hide-details :loading="movieDetailBusy" style="max-width: 200px"
                      :items="[{ title: t('system.movieDetailPage'), value: 'page' },
                               { title: t('system.movieDetailPopup'), value: 'popup' }]"
                      @update:model-value="saveMovieDetail" />
          </template>
        </v-list-item>
        <v-list-item :title="t('system.epgDays')" :subtitle="t('system.epgDaysDesc')">
          <template #append>
            <div class="tmdb-row">
              <v-text-field v-model="epgDays" density="compact" variant="outlined"
                            hide-details type="number" min="1" max="365"
                            style="max-width: 90px" />
              <v-btn v-if="epgDaysDirty" color="primary" variant="flat" size="small"
                     :loading="epgDaysBusy" @click="saveEpgDays">{{ t('common.save') }}</v-btn>
              <v-icon v-else-if="epgDaysSaved" size="18" color="success">mdi-check-circle</v-icon>
            </div>
          </template>
        </v-list-item>
        <v-list-item :title="t('system.epgRefresh')" :subtitle="t('system.epgRefreshDesc')">
          <template #append>
            <div class="tmdb-row">
              <v-text-field v-model="epgMins" density="compact" variant="outlined"
                            hide-details type="number" min="5" max="1440"
                            style="max-width: 90px" />
              <v-btn v-if="epgMinsDirty" color="primary" variant="flat" size="small"
                     :loading="epgMinsBusy" @click="saveEpgMins">{{ t('common.save') }}</v-btn>
              <v-icon v-else-if="epgMinsSaved" size="18" color="success">mdi-check-circle</v-icon>
            </div>
          </template>
        </v-list-item>
        <v-list-item :title="t('system.tmdb')" :subtitle="t('system.tmdbDesc')">
          <template #append>
            <div class="tmdb-row">
              <v-text-field v-model="tmdb" density="compact" variant="outlined"
                            hide-details :type="tmdbShow ? 'text' : 'password'"
                            :append-icon="tmdbShow ? 'mdi-eye-off' : 'mdi-eye'"
                            @click:append="tmdbShow = !tmdbShow" />
              <v-btn v-if="tmdbDirty" color="primary" variant="flat" size="small"
                     :loading="tmdbBusy" @click="saveTmdb">{{ t('common.save') }}</v-btn>
              <v-icon v-else-if="tmdbSaved && tmdbOrig" size="18" color="success">mdi-check-circle</v-icon>
            </div>
          </template>
        </v-list-item>
      </v-list>
    </v-card>

    <!-- servicios externos: Seerr y OMDb -->
    <v-card variant="outlined" class="mt-4">
      <v-card-title class="text-subtitle-2 pt-3">{{ t('system.external') }}</v-card-title>
      <v-card-text>
        <v-text-field v-model="ext.seerrUrl" density="compact" variant="outlined"
                      :label="t('system.seerrUrl')" :hint="t('system.seerrUrlDesc')"
                      persistent-hint placeholder="http://192.168.1.50:5055" class="mb-5" />
        <v-text-field v-model="ext.seerrApiKey" density="compact" variant="outlined"
                      :label="t('system.seerrApiKey')" :hint="t('system.seerrApiKeyDesc')"
                      persistent-hint class="mb-5" />
        <v-text-field v-model="ext.omdbApiKey" density="compact" variant="outlined"
                      :label="t('system.omdbApiKey')" :hint="t('system.omdbApiKeyDesc')"
                      persistent-hint class="mb-3" />
        <div class="d-flex align-center" style="gap: 12px">
          <v-btn color="primary" variant="flat" size="small" :loading="extBusy"
                 :disabled="!extDirty" @click="saveExt">{{ t('common.save') }}</v-btn>
          <v-icon v-if="extSaved && !extDirty" size="18" color="success">mdi-check-circle</v-icon>
        </div>
      </v-card-text>
    </v-card>

    <!-- coincidencia de títulos: patrones afinables por despliegue -->
    <v-card variant="outlined" class="mt-4">
      <v-card-title class="text-subtitle-2 pt-3">{{ t('system.matchTitle') }}</v-card-title>
      <v-card-text>
        <v-text-field v-model="rx.partRegex" density="compact" variant="outlined"
                      :label="t('system.partRegex')" :hint="t('system.partRegexDesc')"
                      :placeholder="rxDflt.partRegex"
                      persistent-hint class="mb-5 rx-field" />
        <v-text-field v-model="rx.cutRegex" density="compact" variant="outlined"
                      :label="t('system.cutRegex')" :hint="t('system.cutRegexDesc')"
                      :placeholder="rxDflt.cutRegex"
                      persistent-hint class="mb-5 rx-field" />
        <v-text-field v-model="rx.junkRegex" density="compact" variant="outlined"
                      :label="t('system.junkRegex')" :hint="t('system.junkRegexDesc')"
                      persistent-hint class="mb-3 rx-field" />
        <div v-if="rxErr" class="text-caption mb-2"
             style="color: rgb(var(--v-theme-error))">{{ rxErr }}</div>
        <div class="d-flex align-center flex-wrap" style="gap: 12px">
          <v-btn color="primary" variant="flat" size="small" :loading="rxBusy"
                 :disabled="!rxDirty" @click="saveRx">{{ t('common.save') }}</v-btn>
          <v-icon v-if="rxSaved && !rxDirty" size="18" color="success">mdi-check-circle</v-icon>
          <v-btn variant="text" size="small" :loading="clrBusy"
                 @click="clearMatchCache">{{ t('system.clearMatchCache') }}</v-btn>
        </div>
        <div class="text-caption text-medium-emphasis mt-2">
          {{ t('system.clearMatchCacheDesc') }}
        </div>
      </v-card-text>
    </v-card>
  </div>
</template>

<style scoped>
.tmdb-row { display: flex; align-items: center; gap: 8px; max-width: 340px; }
.tmdb-row .v-field { min-height: 36px; }
.rx-field input { font-family: monospace; font-size: 12.5px; }
</style>
