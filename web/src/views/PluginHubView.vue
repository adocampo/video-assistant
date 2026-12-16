<script setup>
// The Plugins tab is a hub now: one card per plugin provider that declared
// its own sections (the contract in docs/plugins.md), each opening a view
// with its apartados and, from there, the usual ficha per item. Management
// (install, enable, configure) moved to Ajustes → Plugins — this tab is only
// what the plugins bring to watch. A plugin that declares nothing simply
// doesn't appear: the empty state says where to get more.
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { crumbs } from '../lib/toolbar'
import { primePluginIcons } from '../lib/plugins'
import { hubCards } from '../lib/pluginhub'

const { t } = useI18n()
const router = useRouter()
// the tab is the Plugins tab itself: no grouping label, the entries are the
// plugins (YouTube today, Twitch tomorrow) and the crumb says just «Plugins»
crumbs.value = [{ title: t('nav.plugins') }]

const plugins = ref([])
const loading = ref(true)
const failed = ref(false)

const cards = computed(() => hubCards(plugins.value))

async function load() {
  loading.value = true
  failed.value = false
  try {
    plugins.value = await api.get('/api/plugins')
    primePluginIcons(plugins.value)   // the cards and their icons ride one answer
  } catch {
    plugins.value = []
    failed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(load)

const broken = ref(new Set())
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <div v-if="cards.length" class="hub-grid">
      <div v-for="c in cards" :key="`${c.pluginId}-${c.provider}`" class="hub-card"
           @click="router.push(`/plugins/${c.pluginId}/${encodeURIComponent(c.provider)}`)">
        <v-avatar color="grey-darken-2" rounded="lg" size="44">
          <img v-if="c.icon && !broken.has(c.pluginId)" :src="c.icon" :alt="c.plugin"
               :title="c.plugin" @error="broken.add(c.pluginId)" />
          <v-icon v-else size="22">mdi-puzzle-outline</v-icon>
        </v-avatar>
        <div style="min-width: 0">
          <div class="hub-title">{{ c.title }}</div>
          <div class="hub-sub text-truncate">{{ c.plugin }}</div>
        </div>
        <v-spacer />
        <v-icon size="18" class="text-medium-emphasis">mdi-chevron-right</v-icon>
      </div>
    </div>

    <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
      <template v-if="failed">{{ t('pluginsHub.failed') }}</template>
      <template v-else>{{ t('pluginsHub.empty') }}</template>
      <div class="mt-3">
        <v-btn size="small" variant="tonal" color="primary"
               @click="router.push('/settings/plugins')">
          {{ t('pluginsHub.cta') }}
        </v-btn>
      </div>
    </div>
  </div>
</template>

<style scoped>
.hub-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(300px, 100%), 1fr));
  gap: 14px;
  margin-top: 4px;
}
.hub-card {
  display: flex;
  align-items: center;
  gap: 14px;
  background: rgb(var(--v-theme-surface));
  border-radius: 12px;
  padding: 16px;
  cursor: pointer;
  min-width: 0;
}
.hub-card:hover { background: #2a2a2a; }
.hub-card .v-avatar img {
  width: 100%; height: 100%; object-fit: cover; border-radius: inherit;
}
.hub-title { font-size: 15px; font-weight: 500; }
.hub-sub { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
</style>
