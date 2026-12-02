<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { crumbs } from '../lib/toolbar'
import VassLogo from '../components/VassLogo.vue'
import SectionCard from '../components/SectionCard.vue'

const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.about.title') }]
const sys = ref(null)
onMounted(async () => {
  sys.value = await api.get('/api/system').catch(() => null)
})
</script>

<template>
  <div class="d-flex flex-column ga-4 mx-auto" style="max-width: 900px">
    <v-card class="vass-card" variant="flat">
      <v-card-text class="d-flex flex-column align-center text-center py-8">
        <VassLogo :size="72" />
        <div class="text-h5 mt-4">{{ t('app.name') }}</div>
        <div class="text-body-2 text-medium-emphasis mt-1">
          {{ t('app.tagline') }}
        </div>
        <v-chip v-if="sys" class="mt-3" variant="tonal" color="primary">
          v{{ sys.version }}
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

    <!-- la ficha técnica vive aquí: no es un ajuste, es información -->
    <SectionCard v-if="sys" icon="mdi-information-outline" color="#9e9e9e"
                 :title="t('about.info')">
      <v-list lines="two" density="compact" class="mx-n6 my-n2">
        <v-list-item :title="t('system.version')" :subtitle="sys.version" />
        <v-list-item :title="t('system.python')" :subtitle="sys.python" />
        <v-list-item :title="t('system.dataDir')" :subtitle="sys.data_dir" />
        <v-list-item :title="t('system.subCache')" :subtitle="sys.subcache" />
      </v-list>
    </SectionCard>
  </div>
</template>
