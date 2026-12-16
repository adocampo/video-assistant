<script setup>
import { useI18n } from 'vue-i18n'
import SettingsCard from '../components/SettingsCard.vue'
import { toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import { useHubView } from '../lib/hubview'

const { t } = useI18n()
// the grid/list button in the toolbar is the common pattern across hubs
const view = useHubView('vass-settings-view')
// the toolbar is deterministic: this view pins the refs the hook doesn't use
toolbarMenu.value = null
toolbarCrumb.value = ''

const cards = [
  { key: 'sources', icon: 'mdi-database-import', color: '#2979ff', to: '/settings/sources' },
  { key: 'players', icon: 'mdi-tune', color: '#00bfa5', to: '/settings/players' },
  { key: 'transcoding', icon: 'mdi-memory', color: '#ff7043', to: '/plugins/transcode' },
  { key: 'homeassistant', icon: 'mdi-home-automation', color: '#43a047', to: '/plugins/homeassistant' },
  { key: 'plugins', icon: 'mdi-puzzle-outline', color: '#7e57c2', to: '/settings/plugins' },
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
