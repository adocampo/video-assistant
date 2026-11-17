<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import DetailHeader from '../components/DetailHeader.vue'

const { t } = useI18n()
const sys = ref(null)
const health = ref(null)

onMounted(async () => {
  sys.value = await api.get('/api/system').catch(() => null)
  health.value = await api.get('/api/health').catch(() => null)
})
</script>

<template>
  <div>
    <DetailHeader icon="mdi-server" :title="t('settings.system.title')" />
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
  </div>
</template>
