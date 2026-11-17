<script setup>
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useTheme } from 'vuetify'
import { setLocale } from '../i18n'
import DetailHeader from '../components/DetailHeader.vue'

const { t, locale } = useI18n()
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
  localStorage.setItem('va-theme', th)
}
</script>

<template>
  <div>
    <DetailHeader icon="mdi-palette" :title="t('settings.interface.title')" />
    <v-card variant="outlined" class="mb-4">
      <v-card-title>{{ t('common.language') }}</v-card-title>
      <v-card-text>
        <v-btn-toggle v-model="lang" mandatory divided @update:model-value="pickLang">
          <v-btn value="en">English</v-btn>
          <v-btn value="es">Español</v-btn>
        </v-btn-toggle>
      </v-card-text>
    </v-card>
    <v-card variant="outlined">
      <v-card-title>{{ t('common.theme') }}</v-card-title>
      <v-card-text>
        <v-btn-toggle v-model="themeName" mandatory divided @update:model-value="pickTheme">
          <v-btn value="dark">
            <v-icon start>mdi-weather-night</v-icon>{{ t('common.dark') }}
          </v-btn>
          <v-btn value="light">
            <v-icon start>mdi-weather-sunny</v-icon>{{ t('common.light') }}
          </v-btn>
        </v-btn-toggle>
      </v-card-text>
    </v-card>
  </div>
</template>
