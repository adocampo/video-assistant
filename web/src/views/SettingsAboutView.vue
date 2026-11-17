<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import DetailHeader from '../components/DetailHeader.vue'
import VaLogo from '../components/VaLogo.vue'

const { t } = useI18n()
const health = ref(null)
onMounted(async () => {
  health.value = await api.get('/api/health').catch(() => null)
})
</script>

<template>
  <div>
    <DetailHeader icon="mdi-information" :title="t('settings.about.title')" />
    <v-card variant="outlined">
      <v-card-text class="d-flex flex-column align-center text-center py-8">
        <VaLogo :size="72" />
        <div class="text-h5 mt-4">{{ t('app.name') }}</div>
        <div class="text-body-2 text-medium-emphasis mt-1">
          {{ t('app.tagline') }}
        </div>
        <v-chip v-if="health" class="mt-3" variant="tonal" color="primary">
          v{{ health.version }}
        </v-chip>
        <div class="text-caption text-medium-emphasis mt-4">
          {{ t('about.stack') }}
        </div>
        <div class="text-body-2 text-medium-emphasis mt-6 font-italic"
             style="max-width: 480px">
          «{{ t('about.motto') }}»
        </div>
      </v-card-text>
    </v-card>
  </div>
</template>
