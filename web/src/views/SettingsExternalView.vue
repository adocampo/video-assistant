<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { gsettings, loadSettings, saveSettings } from '../lib/settings'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'

const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.system.title'), to: '/settings/system' },
                { title: t('system.external') }]

const ext = ref({ tmdbApiKey: '', seerrUrl: '', seerrApiKey: '', omdbApiKey: '',
                  whereCountry: 'ES' })
// the country the «where to watch» shelf is read for: catalogs are per
// country (a Polish plugin wants Poland's Netflix, not Spain's). The list is
// a convenience, not a cage: editable_combobox takes any ISO-2.
const COUNTRIES = ['ES', 'MX', 'AR', 'CO', 'GB', 'IE', 'US', 'CA', 'FR', 'DE',
                   'IT', 'PT', 'PL', 'BR', 'NL', 'SE', 'NO', 'DK', 'FI']
const extOrig = ref({ ...ext.value })
const extBusy = ref(false)
const extSaved = ref(false)
const extDirty = computed(() =>
  Object.keys(ext.value).some((k) => ext.value[k] !== extOrig.value[k]))
watch(ext, () => { extSaved.value = false }, { deep: true })
const showTmdb = ref(false)
const showSeerr = ref(false)

onMounted(async () => {
  await loadSettings()
  ext.value = {
    tmdbApiKey: gsettings.value.tmdbApiKey || '',
    seerrUrl: gsettings.value.seerrUrl || '',
    seerrApiKey: gsettings.value.seerrApiKey || '',
    omdbApiKey: gsettings.value.omdbApiKey || '',
    whereCountry: (gsettings.value.whereCountry || 'ES').toUpperCase(),
  }
  extOrig.value = { ...ext.value }
})

async function saveExt() {
  extBusy.value = true
  try {
    const e = { ...ext.value }
    e.seerrUrl = e.seerrUrl.trim().replace(/\/+$/, '')
    e.tmdbApiKey = e.tmdbApiKey.trim()
    e.whereCountry = (e.whereCountry || 'ES').trim().toUpperCase().slice(0, 2) || 'ES'
    await saveSettings(e)
    extOrig.value = { ...e }
    ext.value = { ...e }
    extSaved.value = true
  } catch { /* the button stays enabled */ }
  finally { extBusy.value = false }
}
</script>

<template>
  <div class="mx-auto" style="max-width: 900px">
    <SectionCard icon="mdi-cloud-sync-outline" color="#7c4dff"
                 :title="t('system.external')" :desc="t('system.externalDesc')">
      <v-text-field v-model="ext.tmdbApiKey" density="compact" variant="outlined"
                    :label="t('system.tmdb')" :hint="t('system.tmdbDesc')"
                    persistent-hint class="mb-5"
                    :type="showTmdb ? 'text' : 'password'"
                    :append-icon="showTmdb ? 'mdi-eye-off' : 'mdi-eye'"
                    @click:append="showTmdb = !showTmdb" />
      <v-text-field v-model="ext.seerrUrl" density="compact" variant="outlined"
                    :label="t('system.seerrUrl')" :hint="t('system.seerrUrlDesc')"
                    persistent-hint placeholder="http://192.168.1.50:5055" class="mb-5" />
      <v-text-field v-model="ext.seerrApiKey" density="compact" variant="outlined"
                    :label="t('system.seerrApiKey')" :hint="t('system.seerrApiKeyDesc')"
                    persistent-hint class="mb-5"
                    :type="showSeerr ? 'text' : 'password'"
                    :append-icon="showSeerr ? 'mdi-eye-off' : 'mdi-eye'"
                    @click:append="showSeerr = !showSeerr" />
      <v-text-field v-model="ext.omdbApiKey" density="compact" variant="outlined"
                    :label="t('system.omdbApiKey')" :hint="t('system.omdbApiKeyDesc')"
                    persistent-hint class="mb-4" />
      <v-combobox v-model="ext.whereCountry" density="compact" variant="outlined"
                  :items="COUNTRIES" :label="t('system.whereCountry')"
                  :hint="t('system.whereCountryDesc')" persistent-hint
                  class="mb-4" return-object />
      <div class="d-flex align-center" style="gap: 12px">
        <v-btn color="primary" variant="flat" size="small" :loading="extBusy"
               :disabled="!extDirty" @click="saveExt">{{ t('common.save') }}</v-btn>
        <v-icon v-if="extSaved && !extDirty" size="18" color="success">mdi-check-circle</v-icon>
      </div>
    </SectionCard>
  </div>
</template>
