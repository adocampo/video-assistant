<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import DetailHeader from '../components/DetailHeader.vue'

const { t } = useI18n()
const status = ref(null)
onMounted(async () => {
  status.value = await api.get('/api/ha/status').catch(() => null)
})
</script>

<template>
  <div>
    <DetailHeader icon="mdi-home-automation" :title="t('ha.title')" />
    <template v-if="status">
      <v-alert v-if="!status.configured" type="warning" variant="tonal"
               :title="t('ha.notConfigured')">
        {{ t('ha.notConfiguredText') }}
      </v-alert>
      <v-alert v-else-if="status.ok" type="success" variant="tonal"
               :title="t('ha.connectedAs', { name: status.as })">
        {{ t('ha.note') }}
      </v-alert>
      <v-alert v-else type="error" variant="tonal"
               :title="t('ha.error', { error: status.error })">
        {{ t('ha.note') }}
      </v-alert>
    </template>
  </div>
</template>
