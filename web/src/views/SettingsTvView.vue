<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { gsettings, loadSettings, saveSettings } from '../lib/settings'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'
import SettingRow from '../components/SettingRow.vue'

const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.system.title'), to: '/settings/system' },
                { title: t('system.tv') }]

const epgDays = ref(30)
const epgDaysOrig = ref(30)
const epgDaysBusy = ref(false)
const epgDaysSaved = ref(false)
const epgDaysDirty = computed(() => epgDays.value !== epgDaysOrig.value)
watch(epgDays, () => { epgDaysSaved.value = false })
const epgMins = ref(30)
const epgMinsOrig = ref(30)
const epgMinsBusy = ref(false)
const epgMinsSaved = ref(false)
const epgMinsDirty = computed(() => epgMins.value !== epgMinsOrig.value)
watch(epgMins, () => { epgMinsSaved.value = false })
const teleOn = ref(true)
const teleBusy = ref(false)

onMounted(async () => {
  await loadSettings()
  epgDays.value = epgDaysOrig.value = Number(gsettings.value.epgDays) || 30
  epgMins.value = epgMinsOrig.value = Number(gsettings.value.epgRefreshMins) || 30
  teleOn.value = gsettings.value.teleEpgEnabled !== false
})

async function saveEpgDays() {
  epgDaysBusy.value = true
  try {
    const d = Math.min(365, Math.max(1, Number(epgDays.value) || 30))
    await saveSettings({ epgDays: d })
    epgDays.value = epgDaysOrig.value = d
    epgDaysSaved.value = true
  } catch { /* the button stays enabled */ }
  finally { epgDaysBusy.value = false }
}

async function saveEpgMins() {
  epgMinsBusy.value = true
  try {
    const m = Math.min(1440, Math.max(5, Number(epgMins.value) || 30))
    await saveSettings({ epgRefreshMins: m })
    epgMins.value = epgMinsOrig.value = m
    epgMinsSaved.value = true
  } catch { /* the button stays enabled */ }
  finally { epgMinsBusy.value = false }
}

async function toggleTele(v) {
  teleBusy.value = true
  try { await saveSettings({ teleEpgEnabled: v }) }
  catch { teleOn.value = !v }        // the switch snaps back on failure
  finally { teleBusy.value = false }
}
</script>

<template>
  <div class="mx-auto" style="max-width: 900px">
    <SectionCard icon="mdi-television-guide" color="#2979ff"
                 :title="t('system.tv')" :desc="t('system.tvDesc')">
      <SettingRow :title="t('system.epgDays')" :desc="t('system.epgDaysDesc')">
        <v-text-field v-model="epgDays" density="compact" variant="outlined"
                      hide-details type="number" min="1" max="365"
                      style="width: 90px" />
        <v-btn v-if="epgDaysDirty" color="primary" variant="flat" size="small"
               :loading="epgDaysBusy" @click="saveEpgDays">{{ t('common.save') }}</v-btn>
        <v-icon v-else-if="epgDaysSaved" size="18" color="success">mdi-check-circle</v-icon>
      </SettingRow>
      <SettingRow :title="t('system.epgRefresh')" :desc="t('system.epgRefreshDesc')">
        <v-text-field v-model="epgMins" density="compact" variant="outlined"
                      hide-details type="number" min="5" max="1440"
                      style="width: 90px" />
        <v-btn v-if="epgMinsDirty" color="primary" variant="flat" size="small"
               :loading="epgMinsBusy" @click="saveEpgMins">{{ t('common.save') }}</v-btn>
        <v-icon v-else-if="epgMinsSaved" size="18" color="success">mdi-check-circle</v-icon>
      </SettingRow>
      <SettingRow :title="t('system.teleEpg')" :desc="t('system.teleEpgDesc')">
        <v-switch v-model="teleOn" color="primary" hide-details density="compact"
                  :loading="teleBusy" @update:model-value="toggleTele" />
      </SettingRow>
    </SectionCard>
  </div>
</template>


