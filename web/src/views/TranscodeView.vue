<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { gsettings, loadSettings, saveSettings } from '../lib/settings'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'
import SettingRow from '../components/SettingRow.vue'

const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.transcoding.title') }]
const health = ref(null)
const sys = ref(null)
const pgs = ref(false)
const pgsBusy = ref(false)

onMounted(async () => {
  health.value = await api.get('/api/health').catch(() => null)
  sys.value = await api.get('/api/system').catch(() => null)
  await loadSettings()
  pgs.value = !!gsettings.value.pgsSubs
})

async function togglePgs() {
  pgsBusy.value = true
  try { await saveSettings({ pgsSubs: pgs.value }) }
  catch { pgs.value = !pgs.value }          // no se guardó: revertir
  finally { pgsBusy.value = false }
}
</script>

<template>
  <div class="d-flex flex-column ga-4 mx-auto" style="max-width: 900px">

    <!-- el músculo: qué transcodifica y cuántas cosas a la vez -->
    <SectionCard v-if="health" icon="mdi-memory" color="#ff7043"
                 :title="t('transcode.encoder')">
      <SettingRow :title="t('transcode.gpu')" :desc="health.gpu.note">
        <v-chip size="small" variant="tonal"
                :color="health.gpu.nvenc ? 'success' : 'warning'">
          <v-icon start size="15">
            {{ health.gpu.nvenc ? 'mdi-check-circle' : 'mdi-help-circle' }}
          </v-icon>
          {{ health.gpu.nvenc ? t('transcode.available') : t('transcode.cpu') }}
        </v-chip>
      </SettingRow>
      <SettingRow :title="t('transcode.sessions')" :desc="t('transcode.sessionsDesc')">
        <span class="text-body-1">{{ health.transcode_sessions }} /
          {{ sys?.max_sessions ?? '∞' }}</span>
      </SettingRow>
    </SectionCard>

    <!-- subtítulos: el quemado PGS vive aquí, es un ajuste de codificación -->
    <SectionCard icon="mdi-subtitles-outline" color="#00acc1"
                 :title="t('transcode.subtitles')">
      <SettingRow :title="t('system.pgs')" :desc="t('system.pgsDesc')">
        <v-switch v-model="pgs" color="primary" hide-details density="compact"
                  :loading="pgsBusy" @update:model-value="togglePgs" />
      </SettingRow>
    </SectionCard>

    <!-- valores globales: la finura por reproductor se ajusta en Reproductores -->
    <SectionCard v-if="sys" icon="mdi-tune-variant" color="#7c4dff"
                 :title="t('transcode.defaults')" :desc="t('transcode.defaultsDesc')">
      <SettingRow :title="t('system.defaultMaxh')" :desc="t('transcode.defaultMaxhDesc')">
        <span class="text-body-1">{{ sys.default_maxh }}p</span>
      </SettingRow>
      <SettingRow :title="t('system.bitrate')" :desc="t('transcode.bitrateDesc')">
        <span class="text-body-1">{{ sys.bitrate }}</span>
      </SettingRow>
      <div class="text-caption text-medium-emphasis mt-2">
        {{ t('transcode.defaultsNote') }}
      </div>
    </SectionCard>
  </div>
</template>
