<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import {
  Clapperboard, Compass, Cpu, Database, EllipsisVertical, Eye, EyeOff, Folder,
  House, Info, Palette, Search, Server, Settings, SquarePen, TvMinimal, Users,
} from 'lucide-vue-next'
import { api } from '../lib/api'
import { toolbarAction, toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import { nowPlaying, startNowPolling, stopOn } from '../lib/players'
import { webPlayer } from '../lib/webplayer'
import WebPlayerBar from '../components/WebPlayerBar.vue'
import VaLogo from '../components/VaLogo.vue'
import UserAvatar from '../components/UserAvatar.vue'
import UserMenuContent from '../components/UserMenuContent.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const me = ref(null)
const menu = ref(false)
const rail = ref(false)

// toast global: cualquier vista puede lanzarlo con window.dispatchEvent(
// new CustomEvent('va:toast', { detail: 'texto' }))
const toastText = ref('')
let toastTimer = null
function onVaToast(e) {
  toastText.value = e.detail
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toastText.value = '' }, 3500)
}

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
  startNowPolling()
  // ProfileView avisa cuando cambia el perfil (avatar, nombre...)
  window.addEventListener('va:me', () => refreshMe().catch(() => {}))
  window.addEventListener('va:toast', onVaToast)
})
onUnmounted(() => window.removeEventListener('va:me', refreshMe))

async function logout() {
  await api.post('/api/auth/logout').catch(() => {})
  router.push('/login')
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

// "Subir un nivel": padre de la ruta actual, solo si ese padre existe como
// página (los items del sidebar no tienen padre, sus subpáginas sí)
const parentRoute = computed(() => {
  void route.fullPath // reevaluar en cada navegación
  const idx = route.path.lastIndexOf('/')
  if (idx <= 0) return null // raíz o nivel superior (/algo)
  const parent = route.path.slice(0, idx)
  return router.resolve(parent).matched.length ? parent : null
})

// --- modo edición de la barra lateral (como el "Menú de edición" de MA) ---
const EDIT_KEY = 'va-sidebar'
const editMode = ref(false)
const renameDialog = ref(false)
const renameTarget = ref('')
const renameValue = ref('')

function emptyCfg() { return { sections: {}, items: {} } }
function loadCfg() {
  try {
    return { ...emptyCfg(), ...JSON.parse(localStorage.getItem(EDIT_KEY)) }
  } catch {
    return emptyCfg()
  }
}
const sidebarCfg = ref(loadCfg())
const draft = ref(emptyCfg())
const cfg = computed(() => (editMode.value ? draft.value : sidebarCfg.value))

function startEdit() {
  rail.value = false
  draft.value = JSON.parse(JSON.stringify(sidebarCfg.value))
  draft.value.sections ??= {}
  draft.value.items ??= {}
  editMode.value = true
}
function cancelEdit() { editMode.value = false }
function saveEdit() {
  sidebarCfg.value = JSON.parse(JSON.stringify(draft.value))
  localStorage.setItem(EDIT_KEY, JSON.stringify(sidebarCfg.value))
  editMode.value = false
}

function itemCfg(to) { return cfg.value.items?.[to] || {} }
function sectionCfg(key) { return cfg.value.sections?.[key] || {} }
function itemLabel(item) { return itemCfg(item.to).title || t(item.title) }
function sectionLabel(key) { return sectionCfg(key).label || t(key) }

function visibleSections() {
  return sections
    .map(s => ({
      ...s,
      items: s.items.filter(i => editMode.value || !itemCfg(i.to).hidden),
    }))
    .filter(s => editMode.value || !sectionCfg(s.label).hidden)
}

function toggleItem(to) {
  const it = (draft.value.items[to] ??= {})
  it.hidden = !it.hidden
}
function toggleSection(key) {
  const sec = (draft.value.sections[key] ??= {})
  sec.hidden = !sec.hidden
}
function openRename(key) {
  renameTarget.value = key
  renameValue.value = sectionCfg(key).label || t(key)
  renameDialog.value = true
}
function applyRename() {
  const sec = (draft.value.sections[renameTarget.value] ??= {})
  sec.label = renameValue.value.trim() || null
  renameDialog.value = false
}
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
        <div v-for="section in visibleSections()" :key="section.label" class="group"
             :class="{ 'is-rail': rail }">
          <div v-if="!rail" class="group-label">
            <span :class="{ 'edit-hidden': editMode && sectionCfg(section.label).hidden }">
              {{ sectionLabel(section.label) }}
            </span>
            <template v-if="editMode">
              <span class="edit-act" :title="t('menu.rename')"
                    @click="openRename(section.label)">
                <SquarePen :size="15" />
              </span>
              <span class="edit-act" @click="toggleSection(section.label)">
                <EyeOff v-if="sectionCfg(section.label).hidden" :size="15" />
                <Eye v-else :size="15" />
              </span>
            </template>
          </div>
          <div class="menu" :class="{ 'is-rail': rail }">
            <router-link v-for="item in section.items" :key="item.to" :to="item.to"
                         custom v-slot="{ navigate }">
              <v-tooltip :text="itemLabel(item)" :disabled="!rail || editMode"
                         location="right">
                <template #activator="{ props: tip }">
                  <div v-bind="tip" class="menu-btn"
                       :class="{ active: isActive(item.to) && !editMode,
                                 'edit-hidden': editMode && itemCfg(item.to).hidden }"
                       @click="editMode || navigate()">
                    <component :is="icons[item.icon]" :size="16" />
                    <span v-if="!rail" class="menu-label">{{ itemLabel(item) }}</span>
                    <span v-if="item.badge && !rail && !editMode" class="menu-shortcut">
                      {{ item.badge }}
                    </span>
                    <span v-if="editMode && !rail" class="edit-act"
                          @click.stop="toggleItem(item.to)">
                      <EyeOff v-if="itemCfg(item.to).hidden" :size="15" />
                      <Eye v-else :size="15" />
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
          <div v-if="editMode"
               class="d-flex align-center justify-end pr-3 pb-1" style="gap: 6px">
            <v-btn variant="text" size="small" @click="cancelEdit">
              {{ t('common.cancel') }}
            </v-btn>
            <v-btn color="primary" variant="flat" size="small" @click="saveEdit">
              {{ t('common.save') }}
            </v-btn>
          </div>
          <div class="d-flex" :class="rail ? 'justify-center' : 'justify-end pr-3'">
            <v-btn icon variant="text" size="x-small" @click="rail = !rail">
              <v-icon size="20">mdi-dock-left</v-icon>
            </v-btn>
          </div>
          <div class="d-flex align-center" :class="rail ? 'justify-center' : 'pl-4 pr-2'">
            <!-- rail: el avatar se centra y abre el menú él solo -->
            <v-menu v-if="rail" v-model="menu" location="top" offset="8">
              <template #activator="{ props }">
                <UserAvatar v-bind="props" :user="me" :size="32"
                            style="cursor: pointer" />
              </template>
              <UserMenuContent :me="me" @logout="logout" @edit-menu="startEdit"
                               @close-menu="menu = false" />
            </v-menu>
            <template v-else>
              <UserAvatar :user="me" :size="32" />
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
                <UserMenuContent :me="me" @logout="logout" @edit-menu="startEdit"
                                 @close-menu="menu = false" />
              </v-menu>
            </template>
          </div>
        </div>
      </template>
    </v-navigation-drawer>

    <v-main>
      <!-- Toolbar de MA: 55px sticky, icono 20 + título 1rem/500 + subtítulo.
           Vive dentro de v-main para heredar el offset del drawer -->
      <div class="va-toolbar">
        <component :is="toolbarIcon" v-if="toolbarIcon" :size="20" />
        <div class="va-toolbar-heading">
          <span class="va-toolbar-title">{{ t($route.meta.titleKey || 'app.name') }}</span>
          <span v-if="$route.meta.subKey || toolbarCrumb" class="va-toolbar-sub">
            {{ toolbarCrumb || t($route.meta.subKey) }}
          </span>
        </div>
        <v-spacer />
        <v-btn v-if="parentRoute" icon="mdi-arrow-left" variant="text"
               :title="t('common.back')" @click="router.push(parentRoute)" />
        <v-btn v-if="toolbarAction" icon variant="text"
               :title="toolbarAction.title" @click="toolbarAction.onClick">
          <v-icon>{{ toolbarAction.icon }}</v-icon>
        </v-btn>
        <v-menu v-if="toolbarMenu" :offset="8" location="bottom end">
          <template #activator="{ props }">
            <v-btn v-bind="props" icon variant="text">
              <v-icon>mdi-dots-vertical</v-icon>
            </v-btn>
          </template>
          <v-list density="compact" min-width="240" class="py-1">
            <v-list-item v-for="it in toolbarMenu.items" :key="it.label"
                         @click="it.onClick()">
              <template #prepend>
                <v-icon size="18">{{ it.icon }}</v-icon>
              </template>
              <v-list-item-title>{{ it.label }}</v-list-item-title>
              <template v-if="it.checked" #append>
                <v-icon size="16" color="primary">mdi-check</v-icon>
              </template>
            </v-list-item>
          </v-list>
        </v-menu>
      </div>
      <v-container class="py-4 w-100" fluid>
        <router-view />
      </v-container>

      <!-- «Reproduciendo ahora» (MA-style), fija abajo; sube si hay reproductor web -->
      <div v-if="nowPlaying.some((n) => n.playing || n.title)" class="np-bar"
           :style="webPlayer.active ? 'bottom: 64px' : ''">
        <template v-for="n in nowPlaying.filter((x) => x.playing || x.title)" :key="n.id">
          <v-icon size="20" :color="n.playing ? 'primary' : 'grey'">
            {{ n.playing ? 'mdi-play-circle' : 'mdi-stop-circle-outline' }}
          </v-icon>
          <div class="np-text">
            <div class="np-title text-truncate">{{ n.title || n.name }}</div>
            <div class="np-sub">{{ n.name }}<span v-if="n.error"> · {{ n.error }}</span></div>
          </div>
          <v-btn v-if="n.playing" icon variant="text" size="small"
                 :title="t('play.stop')" @click="stopOn(n.id)">
            <v-icon size="20">mdi-stop</v-icon>
          </v-btn>
        </template>
      </div>

      <!-- reproductor web integrado -->
      <WebPlayerBar />
    </v-main>

    <!-- Diálogo: renombrar sección -->
    <v-dialog v-model="renameDialog" max-width="380">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <v-card-title class="text-h6">{{ t('menu.rename') }}</v-card-title>
        <v-card-text>
          <v-text-field v-model="renameValue" variant="outlined"
                        density="comfortable" autofocus hide-details="auto"
                        @keyup.enter="applyRename" />
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="renameDialog = false">
            {{ t('common.cancel') }}
          </v-btn>
          <v-btn color="primary" @click="applyRename">
            {{ t('common.save') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </v-layout>

  <!-- toast global estilo MA (avisa de reproducciones al cerrar diálogos) -->
  <div v-if="toastText" class="va-toast">{{ toastText }}</div>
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
  justify-content: space-between;
  padding: 0 8px;
  font-size: 14px;
  font-weight: 500;
  color: rgba(255, 255, 255, 0.7);
}
/* modo edición: acciones a la derecha y elementos ocultos tachados */
.edit-act {
  margin-left: 10px;
  display: inline-flex;
  align-items: center;
  opacity: 0.65;
  cursor: pointer;
}
.group-label > span:first-child { flex: 1; }
.menu-btn .edit-act { margin-left: auto; }
.edit-act:hover { opacity: 1; }
.edit-hidden {
  text-decoration: line-through;
  opacity: 0.45;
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
  z-index: 4;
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
.np-bar {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 1590;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 20px;
  background: #181818;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}
.np-text { min-width: 0; max-width: 40vw; }
.np-title { font-size: 13.5px; }
.np-sub { font-size: 11.5px; color: #a0a0a0; }
.va-toast {
  position: fixed;
  left: 50%;
  bottom: 80px;
  transform: translateX(-50%);
  z-index: 3000;
  background: #e4f6e8;
  color: #1e7d37;
  border-radius: 8px;
  padding: 10px 18px;
  font-size: 14px;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4);
}
</style>
