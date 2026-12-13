<script setup>
import { useI18n } from 'vue-i18n'
import { crumbs, toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import { useHubView } from '../lib/hubview'
import SettingsCard from '../components/SettingsCard.vue'

// Settings → System is a hub: each category lives on its own subpage, and the
// breadcrumb (Settings › System › category) leads you back.
const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.system.title') }]
const view = useHubView('vass-system-view')
toolbarMenu.value = null
toolbarCrumb.value = ''

const cards = [
  { key: 'playback', icon: 'mdi-play-circle-outline', color: '#fb8c00',
    to: '/settings/system/playback' },
  { key: 'tv', icon: 'mdi-television-guide', color: '#2979ff',
    to: '/settings/system/tv' },
  { key: 'external', icon: 'mdi-cloud-sync-outline', color: '#7c4dff',
    to: '/settings/system/external' },
  { key: 'match', icon: 'mdi-file-search-outline', color: '#00acc1',
    to: '/settings/system/matching' },
]
</script>

<template>
  <v-row v-if="view === 'grid'">
    <v-col v-for="c in cards" :key="c.key" cols="12" sm="6" md="4">
      <SettingsCard :icon="c.icon" :color="c.color" :to="c.to"
                    :title="t(`system.${c.key}`)"
                    :desc="t(`system.${c.key}Desc`)" />
    </v-col>
  </v-row>
  <div v-else class="d-flex flex-column ga-2 mx-auto" style="max-width: 900px">
    <SettingsCard v-for="c in cards" :key="c.key" :icon="c.icon" :color="c.color"
                  :to="c.to" :title="t(`system.${c.key}`)"
                  :desc="t(`system.${c.key}Desc`)" />
  </div>
</template>
