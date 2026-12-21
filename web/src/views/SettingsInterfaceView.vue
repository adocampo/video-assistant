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

// the hero of the fichas (owner, 21-dic): independent switches riding on
// /api/settings — heroAuto ('off' | 'trailer' | 'theme': the trailer and
// the tune are mutually exclusive, turning one on turns the other off),
// a sound sub-switch each (only live while its mode is on), and the
// fallback (the other source steps in when the preferred one is missing).
// The old trailerAutoplay migrates server-side; the SPA only sees switches.
const heroAuto = ref('off')
const trailerSound = ref(false)
const themeSound = ref(false)
const fallback = ref(false)
const busy = ref(false)
onMounted(async () => {
  await loadSettings()
  heroAuto.value = ['off', 'trailer', 'theme'].includes(gsettings.value.heroAuto)
    ? gsettings.value.heroAuto : 'off'
  trailerSound.value = !!gsettings.value.heroTrailerSound
  themeSound.value = !!gsettings.value.heroThemeSound
  fallback.value = !!gsettings.value.heroFallback
})
async function save(patch) {
  busy.value = true
  try { await saveSettings(patch) }
  finally { busy.value = false }
}
// the two mode switches exclude each other: activating one deactivates the
// other, switching its own off leaves the hero quiet ('off')
function pickTrailer(on) {
  heroAuto.value = on ? 'trailer' : 'off'
  save({ heroAuto: heroAuto.value })
}
function pickThemeSong(on) {
  heroAuto.value = on ? 'theme' : 'off'
  save({ heroAuto: heroAuto.value })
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
      <SettingRow :title="t('interface.heroTrailer')" :desc="t('interface.heroTrailerDesc')">
        <v-switch :model-value="heroAuto === 'trailer'" color="primary"
                  hide-details density="compact" :loading="busy"
                  @update:model-value="pickTrailer" />
      </SettingRow>
      <SettingRow class="sub-row" :title="t('interface.heroTrailerSound')"
                  :desc="t('interface.heroTrailerSoundDesc')">
        <v-switch v-model="trailerSound" color="primary" hide-details
                  density="compact" :disabled="heroAuto !== 'trailer'"
                  :loading="busy"
                  @update:model-value="save({ heroTrailerSound: $event })" />
      </SettingRow>
      <SettingRow :title="t('interface.heroTheme')" :desc="t('interface.heroThemeDesc')">
        <v-switch :model-value="heroAuto === 'theme'" color="primary"
                  hide-details density="compact" :loading="busy"
                  @update:model-value="pickThemeSong" />
      </SettingRow>
      <SettingRow class="sub-row" :title="t('interface.heroThemeSound')"
                  :desc="t('interface.heroThemeSoundDesc')">
        <v-switch v-model="themeSound" color="primary" hide-details
                  density="compact" :disabled="heroAuto !== 'theme'"
                  :loading="busy"
                  @update:model-value="save({ heroThemeSound: $event })" />
      </SettingRow>
      <SettingRow :title="t('interface.heroFallback')" :desc="t('interface.heroFallbackDesc')">
        <v-switch v-model="fallback" color="primary" hide-details
                  density="compact" :loading="busy"
                  @update:model-value="save({ heroFallback: $event })" />
      </SettingRow>
    </SectionCard>
  </div>
</template>

<style scoped>
/* the sound sub-switches hang under their mode: indented, and they only
   answer while the mode above them is on */
.sub-row { padding-left: 26px; }
</style>
