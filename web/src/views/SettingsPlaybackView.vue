<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { gsettings, loadSettings, saveSettings } from '../lib/settings'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'
import SettingRow from '../components/SettingRow.vue'

const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.system.title'), to: '/settings/system' },
                { title: t('system.playback') }]

const gsync = ref(true)
const gsyncBusy = ref(false)
const movieDetail = ref('page')
const movieDetailBusy = ref(false)

onMounted(async () => {
  await loadSettings()
  gsync.value = gsettings.value.groupSync !== false
  movieDetail.value = gsettings.value.movieDetail || 'page'
})

async function toggleGsync() {
  gsyncBusy.value = true
  try { await saveSettings({ groupSync: gsync.value }) }
  catch { gsync.value = !gsync.value }
  finally { gsyncBusy.value = false }
}

async function saveMovieDetail(v) {
  movieDetailBusy.value = true
  try { await saveSettings({ movieDetail: v }) }
  catch { movieDetail.value = v === 'page' ? 'popup' : 'page' }
  finally { movieDetailBusy.value = false }
}
</script>

<template>
  <div class="mx-auto" style="max-width: 900px">
    <SectionCard icon="mdi-play-circle-outline" color="#fb8c00"
                 :title="t('system.playback')" :desc="t('system.playbackDesc')">
      <SettingRow :title="t('system.groupSync')" :desc="t('system.groupSyncDesc')">
        <v-switch v-model="gsync" color="primary" hide-details density="compact"
                  :loading="gsyncBusy" @update:model-value="toggleGsync" />
      </SettingRow>
      <SettingRow :title="t('system.movieDetail')" :desc="t('system.movieDetailDesc')">
        <v-select v-model="movieDetail" density="compact" variant="outlined"
                  hide-details :loading="movieDetailBusy" style="width: 200px"
                  :items="[{ title: t('system.movieDetailPage'), value: 'page' },
                           { title: t('system.movieDetailPopup'), value: 'popup' }]"
                  @update:model-value="saveMovieDetail" />
      </SettingRow>
    </SectionCard>
  </div>
</template>
