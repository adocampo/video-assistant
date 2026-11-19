<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { gsettings, loadSettings, saveSettings } from '../lib/settings'

const { t } = useI18n()
const sys = ref(null)
const health = ref(null)
const pgs = ref(false)
const pgsBusy = ref(false)
const gsync = ref(true)

onMounted(async () => {
  sys.value = await api.get('/api/system').catch(() => null)
  health.value = await api.get('/api/health').catch(() => null)
  await loadSettings()
  pgs.value = !!gsettings.value.pgsSubs
  gsync.value = gsettings.value.groupSync !== false
})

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
      </v-list>
    </v-card>
  </div>
</template>
