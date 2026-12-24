<script setup>
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'

// VASS→Home Assistant connection: service URL and PAT stored in VASS's database
// (Settings → Home Assistant). What is saved here overrides the environment
// variables VASS_HA_URL/VASS_HA_TOKEN, which remain as a fallback for old deployments.
const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.homeassistant.title') }]
const status = ref(null)
const players = ref([])
const url = ref('')
const token = ref('')
const showToken = ref(false)
const saving = ref(false)
// the players VASS gets from HA (Shows, intercoms…): useful info here
const haPlayers = computed(() =>
  players.value.filter((p) => p.kind === 'ha' || p.kind === 'techo5'))

async function refresh() {
  status.value = await api.get('/api/ha/status').catch(() => null)
  players.value = await api.get('/api/players').catch(() => [])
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
    // immediate scan: players show up without waiting for the next cycle
    api.post('/api/players/scan')
      .then(() => window.dispatchEvent(new CustomEvent('vass:ha-synced')))
      .catch(() => {})
    await refresh()
    window.dispatchEvent(new CustomEvent('vass:toast', { detail: t('ha.saved') }))
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast',
      { detail: e.message || String(e) }))
  } finally { saving.value = false }
}
</script>

<template>
  <div class="d-flex flex-column ga-4 mx-auto" style="max-width: 900px">

    <!-- connection status -->
    <SectionCard icon="mdi-home-automation" color="#43a047"
                 :title="t('ha.title')" :desc="t('ha.subtitle')">
      <template #actions>
        <v-chip v-if="status?.ok" size="small" variant="tonal" color="success">
          <v-icon start size="15">mdi-check-circle</v-icon>{{ t('ha.ok') }}
        </v-chip>
        <v-chip v-else-if="status?.configured" size="small" variant="tonal" color="error">
          <v-icon start size="15">mdi-alert-circle</v-icon>{{ t('ha.fail') }}
        </v-chip>
        <v-chip v-else size="small" variant="tonal" color="warning">
          <v-icon start size="15">mdi-help-circle</v-icon>{{ t('ha.notConfigured') }}
        </v-chip>
      </template>

      <v-list v-if="status" lines="two" density="compact" class="mx-n6 my-n2">
        <v-list-item v-if="status.ok" :title="t('ha.connectedAs', { name: status.as })">
          <template #prepend><v-icon size="20" color="success">mdi-account-check</v-icon></template>
        </v-list-item>
        <v-list-item v-else-if="status.configured" :title="t('ha.error', { error: status.error })">
          <template #prepend><v-icon size="20" color="error">mdi-alert-circle</v-icon></template>
        </v-list-item>
        <v-list-item v-else :title="t('ha.notConfiguredText')">
          <template #prepend><v-icon size="20" color="warning">mdi-help-circle</v-icon></template>
        </v-list-item>
        <v-list-item v-if="status.ha_version" :title="t('ha.version')"
                     :subtitle="status.ha_version">
          <template #prepend><v-icon size="20" color="grey">mdi-tag-outline</v-icon></template>
        </v-list-item>
        <v-list-item :title="t('ha.playersFound')"
                     :subtitle="String(haPlayers.length)" />
      </v-list>
    </SectionCard>

    <!-- the connection, right here: no need to touch env vars or restart -->
    <SectionCard icon="mdi-cable-data" color="#2979ff" :title="t('ha.conn')">
      <v-text-field v-model="url" :label="t('ha.url')" density="compact"
                    variant="outlined" placeholder="http://192.168.1.x:8123"
                    class="mb-3" />
      <v-text-field v-model="token" :label="t('ha.token')"
                    density="compact" variant="outlined" class="mb-4"
                    :type="showToken ? 'text' : 'password'"
                    :append-icon="showToken ? 'mdi-eye-off' : 'mdi-eye'"
                    @click:append="showToken = !showToken" />
      <v-btn color="primary" variant="flat" :loading="saving"
             :disabled="!url.trim() && !token.trim()" @click="save">
        {{ t('ha.save') }}
      </v-btn>
    </SectionCard>
  </div>
</template>
