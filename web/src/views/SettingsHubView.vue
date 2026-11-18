<script setup>
import { onUnmounted, ref, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import SettingsCard from '../components/SettingsCard.vue'
import { toolbarAction, toolbarMenu, toolbarCrumb } from '../lib/toolbar'

const { t } = useI18n()
const view = ref(localStorage.getItem('va-settings-view') || 'grid')

function toggleView() {
  view.value = view.value === 'grid' ? 'list' : 'grid'
  localStorage.setItem('va-settings-view', view.value)
}

// el botón de vista vive en el toolbar, arriba a la derecha
// (ojo: el onUnmounted de la vista vieja corre DESPUÉS del setup de la nueva,
// así que solo limpiamos si la acción registrada sigue siendo la nuestra)
let myAction = null
watchEffect(() => {
  myAction = {
    icon: view.value === 'grid' ? 'mdi-view-list-outline' : 'mdi-view-grid-outline',
    title: view.value === 'grid' ? t('settings.viewList') : t('settings.viewGrid'),
    onClick: toggleView,
  }
  toolbarAction.value = myAction
})
// el toolbar es determinista: esta vista fija los tres refs
toolbarMenu.value = null
toolbarCrumb.value = ''
onUnmounted(() => { if (toolbarAction.value === myAction) toolbarAction.value = null })

const cards = [
  { key: 'sources', icon: 'mdi-database-import', color: '#2979ff', to: '/settings/sources' },
  { key: 'players', icon: 'mdi-tune', color: '#00bfa5', to: '/settings/players' },
  { key: 'transcoding', icon: 'mdi-memory', color: '#2979ff', to: '/plugins/transcode' },
  { key: 'homeassistant', icon: 'mdi-home-automation', color: '#43a047', to: '/plugins/homeassistant' },
  { key: 'interface', icon: 'mdi-palette', color: '#fb8c00', to: '/settings/interface' },
  { key: 'users', icon: 'mdi-account-group', color: '#00acc1', to: '/settings/users' },
  { key: 'system', icon: 'mdi-server', color: '#7c4dff', to: '/settings/system' },
  { key: 'about', icon: 'mdi-information', color: '#9e9e9e', to: '/settings/about' },
]
</script>

<template>
  <div>

    <v-row v-if="view === 'grid'">
      <v-col v-for="c in cards" :key="c.key" cols="12" sm="6" md="4">
        <SettingsCard :icon="c.icon" :color="c.color" :to="c.to"
                      :title="t(`settings.${c.key}.title`)"
                      :desc="t(`settings.${c.key}.desc`)" />
      </v-col>
    </v-row>
    <div v-else class="d-flex flex-column ga-2 mx-auto" style="max-width: 900px">
      <SettingsCard v-for="c in cards" :key="c.key" :icon="c.icon" :color="c.color"
                    :to="c.to" :title="t(`settings.${c.key}.title`)"
                    :desc="t(`settings.${c.key}.desc`)" />
    </div>
  </div>
</template>
