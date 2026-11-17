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
    <v-navigation-drawer permanent :rail="rail" :rail-width="48" :scrim="false"
                         width="256" class="va-drawer">
      <!-- Cabecera: logo 30px + título 1.2rem/700 (clon de .sidebar-header de MA) -->
      <div class="va-drawer-header" :class="{ 'is-rail': rail }"
           @click="router.push('/')">
        <VaLogo :size="30" />
        <span v-if="!rail" class="va-drawer-title">{{ t('app.name') }}</span>
      </div>

      <v-list nav class="pt-0 va-nav">
        <template v-for="section in sections" :key="section.label">
          <v-list-subheader v-if="!rail" class="va-subheader">
            {{ t(section.label) }}
          </v-list-subheader>
          <v-list-item
            v-for="item in section.items" :key="item.to" :to="item.to"
            :prepend-icon="item.icon" :title="t(item.title)" :value="item.to"
          >
            <template v-if="item.badge && !rail" #append>
              <span class="text-caption text-medium-emphasis">{{ item.badge }}</span>
            </template>
          </v-list-item>
        </template>
      </v-list>

      <template #append>
        <div class="px-2 pb-2">
          <div class="d-flex" :class="rail ? 'justify-center' : 'justify-end pr-1'">
            <v-btn icon variant="text" size="x-small" @click="rail = !rail">
              <v-icon size="20">mdi-page-layout-sidebar-left</v-icon>
            </v-btn>
          </div>
          <div class="d-flex align-center pl-2 pr-1"
               :class="{ 'justify-center': rail }">
            <v-avatar size="32" color="primary" rounded="lg">
              <v-icon size="20">mdi-account</v-icon>
            </v-avatar>
            <div v-if="!rail" class="ml-3 flex-grow-1" style="min-width: 0">
              <div class="text-truncate" style="font-size: 14px">
                {{ me?.username }}
              </div>
              <div class="text-truncate"
                   style="font-size: 12px; color: #a0a0a0">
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

    <!-- Toolbar: 56px, icono + título, borde inferior #3d3d3d -->
    <v-app-bar flat class="va-toolbar">
      <v-icon v-if="$route.meta.icon" size="20">{{ $route.meta.icon }}</v-icon>
      <span class="va-toolbar-title">
        {{ t($route.meta.titleKey || 'app.name') }}
      </span>
    </v-app-bar>

    <v-main>
      <v-container class="py-4">
        <router-view />
      </v-container>
    </v-main>
  </v-layout>
</template>

<style scoped>
/* ===== Medidas clonadas del CSS real de Music Assistant =====
   sidebar #232323 · item 36px (p-2, text-sm 14px, icono 16px, gap 8px,
   radius 6px) · activo/hover #ffffff1f · label 12px/500 al 70% ·
   header logo 30 + título 1.2rem/700 · toolbar 56px · fondo #181818 */

.va-drawer {
  background: #232323 !important;
  border-right: 1px solid rgba(255, 255, 255, 0.12);
}

.va-drawer-header {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 2px 15px 8px 15px;
  cursor: pointer;
}
.va-drawer-header.is-rail {
  margin: 10px 0 8px;
  justify-content: center;
}
.va-drawer-title {
  font-size: 1.2rem;
  font-weight: 700;
  white-space: nowrap;
}

/* items: 36px, 14px, icono 16px, gap 8px, radius 6px */
.va-nav :deep(.v-list-item) {
  min-height: 36px;
  margin: 2px 8px;
  padding: 0 8px;
  border-radius: 6px;
}
.va-nav :deep(.v-list-item .v-list-item__prepend) {
  margin-inline-end: 8px !important;
}
.va-nav :deep(.v-list-item .v-list-item__prepend .v-icon) {
  font-size: 16px !important;
}
.va-nav :deep(.v-list-item .v-list-item__title) {
  font-size: 14px;
  font-weight: 400;
}
/* activo y hover: sidebar-accent de MA (#ffffff1f), texto blanco */
.va-nav :deep(.v-list-item--active),
.va-nav :deep(.v-list-item:hover) {
  background: rgba(255, 255, 255, 0.12) !important;
  color: #fff !important;
}

/* label de sección: 12px/500, blanco al 70%, h-8 */
.va-subheader {
  height: 32px !important;
  font-size: 12px !important;
  font-weight: 500 !important;
  color: rgba(255, 255, 255, 0.7) !important;
  letter-spacing: normal !important;
  padding-inline: 8px !important;
}

/* toolbar de contenido: 56px con borde */
.va-toolbar :deep(.v-toolbar__content) {
  min-height: 56px;
  padding-inline: 16px;
  gap: 12px;
  border-bottom: 1px solid #3d3d3d;
}
.va-toolbar-title {
  font-size: 16px;
  font-weight: 500;
}
</style>
