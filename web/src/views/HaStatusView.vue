<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'

// Conexión VA→Home Assistant: URL y PAT de servicio guardados en la BD de VA
// (Ajustes → Home Assistant). Lo guardado aquí manda sobre las variables
// VA_HA_URL/VA_HA_TOKEN, que quedan de respaldo para despliegues antiguos.
const { t } = useI18n()
const status = ref(null)
const url = ref('')
const token = ref('')
const showToken = ref(false)
const saving = ref(false)

async function refresh() {
  status.value = await api.get('/api/ha/status').catch(() => null)
}
onMounted(async () => {
  refresh()
  const s = await api.get('/api/settings').catch(() => null)
  if (s) { url.value = s.haUrl || ''; token.value = s.haToken || '' }
})
async function save() {
  saving.value = true
  try {
    await api.put('/api/settings', { haUrl: url.value.trim(),
                                     haToken: token.value.trim() })
    // barrido inmediato: los reproductores aparecen sin esperar al ciclo
    api.post('/api/players/scan').catch(() => {})
    await refresh()
    window.dispatchEvent(new CustomEvent('va:toast', { detail: t('ha.saved') }))
  } catch (e) {
    window.dispatchEvent(new CustomEvent('va:toast',
      { detail: e.message || String(e) }))
  } finally { saving.value = false }
}
</script>

<template>
  <div>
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

    <!-- la conexión, aquí: sin tocar variables de entorno ni reiniciar -->
    <v-card variant="tonal" class="pa-4 mt-4" max-width="560">
      <div class="text-subtitle-2 mb-3">{{ t('ha.conn') }}</div>
      <v-text-field v-model="url" :label="t('ha.url')" density="compact"
                    variant="outlined" placeholder="http://192.168.1.x:8123"
                    class="mb-2" />
      <v-text-field v-model="token" :label="t('ha.token')"
                    density="compact" variant="outlined"
                    :type="showToken ? 'text' : 'password'"
                    :append-icon="showToken ? 'mdi-eye' : 'mdi-eye-off'"
                    @click:append="showToken = !showToken" />
      <v-btn color="primary" variant="flat" :loading="saving"
             :disabled="!url.trim() && !token.trim()" @click="save">
        {{ t('ha.save') }}
      </v-btn>
    </v-card>
  </div>
</template>
