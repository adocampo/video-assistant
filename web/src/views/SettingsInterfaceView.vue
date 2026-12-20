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

// the hero of the fichas (owner, 20-dic): four modes riding on /api/settings
// like the rest of the globals — nothing / trailer muted (the old ON) /
// trailer with sound / the show's theme song. The old boolean migrates
// server-side (true → trailer_muted), and heroMode's default covers the rest.
const heroMode = ref('off')
const modeBusy = ref(false)
onMounted(async () => {
  await loadSettings()
  const ta = gsettings.value.trailerAutoplay
  heroMode.value = typeof ta === 'string' ? ta : (ta ? 'trailer_muted' : 'off')
})
async function pickMode(m) {
  modeBusy.value = true
  try { await saveSettings({ trailerAutoplay: m }) }
  catch { heroMode.value = gsettings.value.trailerAutoplay || 'off' }
  finally { modeBusy.value = false }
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
      <SettingRow :title="t('interface.trailerMode')" :desc="t('interface.trailerModeDesc')">
        <v-btn-toggle v-model="heroMode" mandatory divided density="compact"
                      :loading="modeBusy" @update:model-value="pickMode">
          <v-btn value="off" :title="t('interface.trailerModeOff')">
            <v-icon start>mdi-volume-off</v-icon>{{ t('interface.trailerModeOff') }}
          </v-btn>
          <v-btn value="trailer_muted" :title="t('interface.trailerModeMuted')">
            <v-icon start>mdi-volume-off</v-icon>{{ t('interface.trailerModeMuted') }}
          </v-btn>
          <v-btn value="trailer_sound" :title="t('interface.trailerModeSound')">
            <v-icon start>mdi-volume-high</v-icon>{{ t('interface.trailerModeSound') }}
          </v-btn>
          <v-btn value="theme" :title="t('interface.trailerModeTheme')">
            <v-icon start>mdi-music-circle-outline</v-icon>{{ t('interface.trailerModeTheme') }}
          </v-btn>
        </v-btn-toggle>
      </SettingRow>
    </SectionCard>
  </div>
</template>
