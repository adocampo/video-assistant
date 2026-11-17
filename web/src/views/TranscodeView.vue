<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import DetailHeader from '../components/DetailHeader.vue'

const { t } = useI18n()
const health = ref(null)
onMounted(async () => {
  health.value = await api.get('/api/health').catch(() => null)
})
</script>

<template>
  <div>
    <DetailHeader icon="mdi-memory" :title="t('transcode.title')" />
    <v-row v-if="health">
      <v-col cols="12" sm="6" md="4">
        <v-card variant="tonal">
          <v-card-text>
            <div class="text-overline text-medium-emphasis">{{ t('transcode.gpu') }}</div>
            <div class="text-h6">
              <v-icon :color="health.gpu.nvenc ? 'success' : 'warning'" class="mr-1">
                {{ health.gpu.nvenc ? 'mdi-check-circle' : 'mdi-help-circle' }}
              </v-icon>
              {{ health.gpu.nvenc ? t('transcode.available') : t('transcode.cpu') }}
            </div>
            <div class="text-caption text-medium-emphasis text-truncate">
              {{ health.gpu.note }}
            </div>
          </v-card-text>
        </v-card>
      </v-col>
      <v-col cols="12" sm="6" md="4">
        <v-card variant="tonal">
          <v-card-text>
            <div class="text-overline text-medium-emphasis">{{ t('transcode.sessions') }}</div>
            <div class="text-h6">{{ health.transcode_sessions }}</div>
          </v-card-text>
        </v-card>
      </v-col>
      <v-col cols="12" sm="6" md="4">
        <v-card variant="tonal">
          <v-card-text>
            <div class="text-overline text-medium-emphasis">{{ t('transcode.version') }}</div>
            <div class="text-h6">{{ health.version }}</div>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>
    <v-alert type="info" variant="tonal" class="mt-2">
      {{ t('transcode.note') }}
    </v-alert>
  </div>
</template>
