<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { setLocale } from '../i18n'
import VaLogo from '../components/VaLogo.vue'

const { t, locale } = useI18n()
const router = useRouter()
const me = ref(null)
const menu = ref(false)
const rail = ref(false)

onMounted(async () => {
  try {
    me.value = await api.get('/api/auth/me')
  } catch {
    router.push('/login')
  }
})

async function logout() {
  await api.post('/api/auth/logout').catch(() => {})
  router.push('/login')
}

function toggleLang() {
  setLocale(locale.value === 'en' ? 'es' : 'en')
}

const sections = [
  {
    label: 'nav.explore',
    items: [
      { to: '/', icon: 'mdi-compass-outline', title: 'nav.discover' },
      { to: '/search', icon: 'mdi-magnify', title: 'nav.search', badge: 'Ctrl K' },
      { to: '/browse', icon: 'mdi-folder-outline', title: 'nav.browse' },
    ],
  },
  {
    label: 'nav.library',
    items: [
      { to: '/library/movies', icon: 'mdi-movie-open-outline', title: 'nav.movies' },
      { to: '/library/shows', icon: 'mdi-television-box-outline', title: 'nav.shows' },
      { to: '/library/libraries', icon: 'mdi-database-outline', title: 'nav.libraries' },
    ],
  },
  {
    label: 'nav.plugins',
    items: [
      { to: '/plugins/transcode', icon: 'mdi-memory', title: 'nav.transcode' },
      { to: '/plugins/homeassistant', icon: 'mdi-home-automation', title: 'nav.homeassistant' },
    ],
  },
  {
    label: 'nav.system',
    items: [
      { to: '/settings', icon: 'mdi-cog-outline', title: 'nav.settings' },
    ],
  },
]
</script>

<template>
  <v-layout>
    <v-navigation-drawer permanent :rail="rail" :scrim="false" width="250"
                         class="va-drawer">
      <div class="d-flex align-center pa-4" :class="{ 'justify-center': rail }">
        <VaLogo :size="38" />
        <span v-if="!rail" class="text-h6 ml-3 text-no-wrap font-weight-bold">
          {{ t('app.name') }}
        </span>
      </div>

      <v-list nav class="pt-0 va-nav">
        <template v-for="section in sections" :key="section.label">
          <v-list-subheader v-if="!rail" class="va-subheader">
            {{ t(section.label) }}
          </v-list-subheader>
          <v-list-item
            v-for="item in section.items" :key="item.to" :to="item.to"
            :prepend-icon="item.icon" :title="t(item.title)"
            :value="item.to" rounded="lg"
          >
            <template v-if="item.badge && !rail" #append>
              <span class="text-caption text-medium-emphasis">{{ item.badge }}</span>
            </template>
          </v-list-item>
        </template>
      </v-list>

      <template #append>
        <div class="px-2 pb-3">
          <div class="d-flex" :class="rail ? 'justify-center' : 'justify-end'">
            <v-btn icon variant="text" size="x-small"
                   @click="rail = !rail">
              <v-icon size="20">{{ rail ? 'mdi-dock-right' : 'mdi-dock-left' }}</v-icon>
            </v-btn>
          </div>
          <div class="d-flex align-center px-2" :class="{ 'justify-center': rail }">
            <v-avatar size="38" color="primary">
              <v-icon size="24">mdi-account</v-icon>
            </v-avatar>
            <div v-if="!rail" class="ml-3 flex-grow-1" style="min-width: 0">
              <div class="text-body-2 text-truncate">{{ me?.username }}</div>
              <div class="text-caption text-medium-emphasis text-truncate">
                {{ me?.role === 'admin' ? t('users.admin') : t('users.user') }}
              </div>
            </div>
            <v-menu v-model="menu" location="top" offset="8">
              <template #activator="{ props }">
                <v-btn v-bind="props" icon="mdi-dots-vertical" variant="text"
                       size="small" />
              </template>
              <v-list density="compact" min-width="180">
                <v-list-item prepend-icon="mdi-translate"
                             :title="locale === 'en' ? 'Español' : 'English'"
                             @click="toggleLang" />
                <v-divider />
                <v-list-item prepend-icon="mdi-logout" :title="t('common.logout')"
                             @click="logout" />
              </v-list>
            </v-menu>
          </div>
        </div>
      </template>
    </v-navigation-drawer>

    <v-app-bar flat density="comfortable">
      <v-icon v-if="$route.meta.icon" class="ml-4 mr-3">{{ $route.meta.icon }}</v-icon>
      <v-app-bar-title class="text-body-1 font-weight-medium">
        {{ t($route.meta.titleKey || 'app.name') }}
      </v-app-bar-title>
    </v-app-bar>

    <v-main>
      <v-container class="py-4">
        <router-view />
      </v-container>
    </v-main>
  </v-layout>
</template>

<style scoped>
/* Clon del estilo MA: item activo en gris neutro (no azul), texto blanco */
.va-nav :deep(.v-list-item) {
  min-height: 46px;
  margin: 2px 8px;
}
.va-nav :deep(.v-list-item .v-list-item__title) {
  font-size: 0.95rem;
}
.va-nav :deep(.v-list-item--active) {
  background: rgba(255, 255, 255, 0.10) !important;
  color: rgb(var(--v-theme-on-surface)) !important;
}
.va-nav :deep(.v-list-item:hover) {
  background: rgba(255, 255, 255, 0.06);
}
.va-subheader {
  font-size: 0.9rem;
  letter-spacing: normal;
  opacity: 0.65;
  margin-top: 10px;
}
</style>
