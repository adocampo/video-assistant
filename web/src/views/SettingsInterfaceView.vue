<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useTheme } from 'vuetify'
import { setLocale } from '../i18n'
import { crumbs } from '../lib/toolbar'
import { gsettings, loadSettings, saveSettings } from '../lib/settings'
import SectionCard from '../components/SectionCard.vue'
import SettingRow from '../components/SettingRow.vue'

const { t, locale } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.interface.title') }]
const theme = useTheme()
const lang = ref(locale.value)
const themeName = ref(theme.global.name.value)

function pickLang(l) {
  lang.value = l
  setLocale(l)
}
function pickTheme(th) {
  themeName.value = th
  theme.global.name.value = th
  localStorage.setItem('vass-theme', th)
}

// global trailer autoplay (owner, 20-dic): rides on /api/settings like the
// rest of the globals — off by default; when on, a card with a trailer opens
// with it already rolling, muted (the browsers' autoplay policy)
const trailerAutoplay = ref(false)
const autoplayBusy = ref(false)
onMounted(async () => {
  await loadSettings()
  trailerAutoplay.value = !!gsettings.value.trailerAutoplay
})
async function toggleTrailerAutoplay() {
  autoplayBusy.value = true
  try { await saveSettings({ trailerAutoplay: trailerAutoplay.value }) }
  catch { trailerAutoplay.value = !trailerAutoplay.value }
  finally { autoplayBusy.value = false }
}
</script>

<template>
  <div class="mx-auto" style="max-width: 900px">
    <SectionCard icon="mdi-palette-outline" color="#fb8c00"
                 :title="t('interface.appearance')">
      <SettingRow :title="t('common.language')" :desc="t('interface.languageDesc')">
        <v-btn-toggle v-model="lang" mandatory divided density="compact"
                      @update:model-value="pickLang">
          <v-btn value="en">English</v-btn>
          <v-btn value="es">Spanish</v-btn>
        </v-btn-toggle>
      </SettingRow>
      <SettingRow :title="t('common.theme')" :desc="t('interface.themeDesc')">
        <v-btn-toggle v-model="themeName" mandatory divided density="compact"
                      @update:model-value="pickTheme">
          <v-btn value="dark">
            <v-icon start>mdi-weather-night</v-icon>{{ t('common.dark') }}
          </v-btn>
          <v-btn value="light">
            <v-icon start>mdi-weather-sunny</v-icon>{{ t('common.light') }}
          </v-btn>
        </v-btn-toggle>
      </SettingRow>
    </SectionCard>
    <SectionCard icon="mdi-filmstrip" color="#fb8c00"
                 :title="t('interface.trailers')">
      <SettingRow :title="t('interface.trailerAutoplay')"
                  :desc="t('interface.trailerAutoplayDesc')">
        <v-switch v-model="trailerAutoplay" color="primary" hide-details
                  density="compact" :loading="autoplayBusy"
                  @update:model-value="toggleTrailerAutoplay" />
      </SettingRow>
    </SectionCard>
  </div>
</template>
