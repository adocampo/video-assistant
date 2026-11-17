<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import {
  Clapperboard, Compass, Cpu, Database, EllipsisVertical, Folder, House,
  Info, Palette, Search, Server, Settings, TvMinimal, Users,
} from 'lucide-vue-next'
import { api } from '../lib/api'
import { setLocale } from '../i18n'
import VaLogo from '../components/VaLogo.vue'
import UserMenuContent from '../components/UserMenuContent.vue'

const { t, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const me = ref(null)
const menu = ref(false)
const rail = ref(false)

// MA usa lucide en la sidebar; estos son los iconos comunes exactos
// (compass/search/folder/settings) más los equivalentes para las secciones VA.
const icons = {
  compass: Compass, search: Search, folder: Folder, clapperboard: Clapperboard,
  'tv-minimal': TvMinimal, database: Database, cpu: Cpu, house: House,
  settings: Settings, palette: Palette, users: Users, server: Server, info: Info,
}

async function refreshMe() {
  me.value = await api.get('/api/auth/me')
}

onMounted(async () => {
  try {
    await refreshMe()
  } catch {
    router.push('/login')
  }
  // ProfileView avisa cuando cambia el perfil (avatar, nombre...)
  window.addEventListener('va:me', () => refreshMe().catch(() => {}))
})
onUnmounted(() => window.removeEventListener('va:me', refreshMe))

async function logout() {
  await api.post('/api/auth/logout').catch(() => {})
  router.push('/login')
}

function toggleLang() {
  setLocale(locale.value === 'en' ? 'es' : 'en')
}

function isActive(to) {
  return to === '/' ? route.path === '/' : route.path.startsWith(to)
}

const sections = [
  {
    label: 'nav.explore',
    items: [
      { to: '/', icon: 'compass', title: 'nav.discover' },
      { to: '/search', icon: 'search', title: 'nav.search', badge: 'Ctrl K' },
      { to: '/browse', icon: 'folder', title: 'nav.browse' },
    ],
  },
  {
    label: 'nav.library',
    items: [
      { to: '/library/movies', icon: 'clapperboard', title: 'nav.movies' },
      { to: '/library/shows', icon: 'tv-minimal', title: 'nav.shows' },
      { to: '/library/libraries', icon: 'database', title: 'nav.libraries' },
    ],
  },
  {
    label: 'nav.plugins',
    items: [
      { to: '/plugins/transcode', icon: 'cpu', title: 'nav.transcode' },
      { to: '/plugins/homeassistant', icon: 'house', title: 'nav.homeassistant' },
    ],
  },
  {
    label: 'nav.system',
    items: [
      { to: '/settings', icon: 'settings', title: 'nav.settings' },
    ],
  },
]

const toolbarIcon = computed(() => icons[route.meta.lucide])
</script>

<template>
  <v-layout>
    <v-navigation-drawer permanent :rail="rail" :rail-width="48" :scrim="false"
                         width="256" class="va-drawer">
      <!-- .sidebar-header de MA: logo 30 + título 1.2rem/700 -->
      <div class="sidebar-header" :class="{ 'is-rail': rail }"
           @click="router.push('/')">
        <VaLogo :size="30" />
        <div v-if="!rail" class="sidebar-header-title">{{ t('app.name') }}</div>
      </div>

      <!-- SidebarGroup p-2 · label h-8 12px/500/70% · menu gap-4px ·
           button 36px p-2 gap-8 text-14 radius-6 icono 16 -->
      <div class="sidebar-groups">
        <div v-for="section in sections" :key="section.label" class="group"
             :class="{ 'is-rail': rail }">
          <div v-if="!rail" class="group-label">{{ t(section.label) }}</div>
          <div class="menu" :class="{ 'is-rail': rail }">
            <router-link v-for="item in section.items" :key="item.to" :to="item.to"
                         custom v-slot="{ navigate }">
              <v-tooltip :text="t(item.title)" :disabled="!rail" location="right">
                <template #activator="{ props: tip }">
                  <div v-bind="tip" class="menu-btn"
                       :class="{ active: isActive(item.to) }" @click="navigate">
                    <component :is="icons[item.icon]" :size="16" />
                    <span v-if="!rail" class="menu-label">{{ t(item.title) }}</span>
                    <span v-if="item.badge && !rail" class="menu-shortcut">
                      {{ item.badge }}
                    </span>
                  </div>
                </template>
              </v-tooltip>
            </router-link>
          </div>
        </div>
      </div>

      <template #append>
        <div class="pb-2">
          <div class="d-flex" :class="rail ? 'justify-center' : 'justify-end pr-3'">
            <v-btn icon variant="text" size="x-small" @click="rail = !rail">
              <v-icon size="20">mdi-dock-left</v-icon>
            </v-btn>
          </div>
          <div class="d-flex align-center" :class="rail ? 'justify-center' : 'pl-4 pr-2'">
            <!-- rail: el avatar se centra y abre el menú él solo -->
            <v-menu v-if="rail" v-model="menu" location="top" offset="8">
              <template #activator="{ props }">
                <v-avatar v-bind="props" size="32" color="primary" rounded="lg"
                          :image="me?.avatar_url || undefined"
                          style="cursor: pointer">
                  <v-icon v-if="!me?.avatar_url" size="20">mdi-account</v-icon>
                </v-avatar>
              </template>
              <UserMenuContent :me="me" @lang="toggleLang" @logout="logout"
                               @close-menu="menu = false" />
            </v-menu>
            <template v-else>
              <v-avatar size="32" color="primary" rounded="lg"
                        :image="me?.avatar_url || undefined">
                <v-icon v-if="!me?.avatar_url" size="20">mdi-account</v-icon>
              </v-avatar>
              <div class="ml-3 flex-grow-1" style="min-width: 0">
                <div class="text-truncate" style="font-size: 14px">
                  {{ me?.display_name || me?.username }}
                </div>
                <div class="text-truncate" style="font-size: 12px; color: #a0a0a0">
                  {{ me?.username }}
                </div>
              </div>
              <v-menu v-model="menu" location="top" offset="8">
                <template #activator="{ props }">
                  <v-btn v-bind="props" variant="text" size="small">
                    <EllipsisVertical :size="16" />
                  </v-btn>
                </template>
                <UserMenuContent :me="me" @lang="toggleLang" @logout="logout"
                                 @close-menu="menu = false" />
              </v-menu>
            </template>
          </div>
        </div>
      </template>
    </v-navigation-drawer>

    <!-- Toolbar de MA: 55px, icono 20 + título 1rem/500 (+ subtítulo), borde #3d3d3d -->
    <div class="va-toolbar">
      <component :is="toolbarIcon" v-if="toolbarIcon" :size="20" />
      <div class="va-toolbar-heading">
        <span class="va-toolbar-title">{{ t($route.meta.titleKey || 'app.name') }}</span>
        <span v-if="$route.meta.subKey" class="va-toolbar-sub">
          {{ t($route.meta.subKey) }}
        </span>
      </div>
    </div>

    <v-main>
      <v-container class="py-4" fluid>
        <router-view />
      </v-container>
    </v-main>
  </v-layout>
</template>

<style scoped>
/* Valores box-model idénticos al CSS real de MA (docs/ma-style-spec.md) */
.va-drawer {
  background: #232323 !important;
  border-right: 1px solid rgba(255, 255, 255, 0.12);
}

.sidebar-header {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 12px 15px 8px 15px;
  cursor: pointer;
}
.sidebar-header.is-rail {
  margin: 10px 0 8px;
  justify-content: center;
}
.sidebar-header-title {
  font-size: 1.2rem;
  font-weight: 700;
  margin: 3px 0 0 10px;
  white-space: nowrap;
}

.group { padding: 8px 8px 0; }
.group-label {
  height: 32px;
  display: flex;
  align-items: center;
  padding: 0 8px;
  font-size: 14px;
  font-weight: 500;
  color: rgba(255, 255, 255, 0.7);
}
.menu {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-bottom: 8px;
}
/* en rail no queda el hueco de los labels: grupos pegados */
.group.is-rail { padding: 2px 8px 0; }
.menu.is-rail { padding-bottom: 2px; }
.menu-btn {
  display: flex;
  align-items: center;
  gap: 14px;
  height: 36px;
  padding: 8px;
  border-radius: 6px;
  font-size: 14px;
  font-weight: 500;
  line-height: 20px;
  color: #fff;
  text-decoration: none;
  cursor: pointer;
  transition: background-color 0.15s;
}
.menu-btn:hover,
.menu-btn.active {
  background: #ffffff1f;
}
.menu-btn svg { flex: none; }
.menu-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.menu-shortcut {
  margin-left: auto;
  font-size: 12px;
  color: #a0a0a0;
}
/* modo rail: botón 32px centrado (shadcn icon-mode: size-8 p-2) */
:global(.v-navigation-drawer--rail) .menu-btn {
  width: 32px;
  margin: 0 auto;
}

.va-toolbar {
  height: 55px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 20px;
  border-bottom: 1px solid #3d3d3d;
  background: #181818;
  /* fijo arriba: al hacer scroll el contenido pasa por debajo */
  position: sticky;
  top: 0;
  z-index: 5;
  /* el drawer es fijo: desplazamos el toolbar con la variable de v-layout */
  margin-left: var(--v-layout-left, 0px);
  transition: margin-left 0.2s;
}
.va-toolbar-heading {
  display: flex;
  flex-direction: column;
  line-height: 1.2;
}
.va-toolbar-title {
  font-size: 1rem;
  font-weight: 500;
}
.va-toolbar-sub {
  font-size: 0.7rem;
  color: #a0a0a0;
}
</style>
