<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useDisplay } from 'vuetify'
import {
  Clapperboard, Compass, Cpu, Database, EllipsisVertical, Eye, EyeOff, Folder,
  House, Info, Palette, Puzzle, Search, Server, Settings, SquarePen, Tv, TvMinimal, Users,
} from 'lucide-vue-next'
import { api } from '../lib/api'
import { toolbarAction, toolbarMenu, toolbarCrumb, crumbs,
         toolbarTitle, toolbarIcon as toolbarIconOverride } from '../lib/toolbar'
import { startNowPolling } from '../lib/players'
import { loadWatch, loadPrefs } from '../lib/watch'
import { currentTask, startTask, endTask } from '../lib/tasks'
import { loadSettings } from '../lib/settings'
import { loadLibraries, libraryOf } from '../lib/libraries'
import PlayerBar from '../components/PlayerBar.vue'
import VassLogo from '../components/VassLogo.vue'
import UserAvatar from '../components/UserAvatar.vue'
import UserMenuContent from '../components/UserMenuContent.vue'

const { t } = useI18n()
const { smAndDown } = useDisplay()
const route = useRoute()
const router = useRouter()
const me = ref(null)
const menu = ref(false)
const rail = ref(false)
// en móvil el drawer pasa a overlay (temporal) y aparece la barra inferior
const drawer = ref(false)
watch(smAndDown, (m) => { if (!m) drawer.value = false })

// toast global: cualquier vista puede lanzarlo con window.dispatchEvent(
// new CustomEvent('vass:toast', { detail: 'texto' }))
const toastText = ref('')
let toastTimer = null
function onVaToast(e) {
  toastText.value = e.detail
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toastText.value = '' }, 3500)
}

// MA usa lucide en la sidebar; estos son los iconos comunes exactos
// (compass/search/folder/settings) más los equivalentes para las secciones VASS.
const icons = {
  compass: Compass, search: Search, folder: Folder, clapperboard: Clapperboard,
  'tv-minimal': TvMinimal, tv: Tv, database: Database, cpu: Cpu, house: House,
  settings: Settings, palette: Palette, users: Users, server: Server, info: Info,
  puzzle: Puzzle,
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
  loadWatch()
  loadPrefs()      // pistas de audio/subs elegidas por ítem
  loadSettings()   // p.ej. movieDetail decide si la peli abre a página o popup
  loadLibraries().catch(() => {})   // el toolbar quiere nombre de librería ya
  // ProfileView avisa cuando cambia el perfil (avatar, nombre...)
  window.addEventListener('vass:me', () => refreshMe().catch(() => {}))
  window.addEventListener('vass:toast', onVaToast)
  // refresco largo (Plex re-escaneando): spinner en la sidebar desde
  // cualquier página, no solo donde se disparó
  window.addEventListener('vass:busy', (e) => {
    if (e.detail?.on) startTask('refresh', t('shell.refreshing'))
    else endTask('refresh')
  })
})
onUnmounted(() => window.removeEventListener('vass:me', refreshMe))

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
      { to: '/movies', icon: 'clapperboard', title: 'nav.movies' },
      { to: '/series', icon: 'tv-minimal', title: 'nav.shows' },
      { to: '/tv', icon: 'tv', title: 'nav.tv' },
      { to: '/library/libraries', icon: 'database', title: 'nav.libraries' },
    ],
  },
  {
    label: 'nav.plugins',
    items: [
      { to: '/plugins', icon: 'puzzle', title: 'nav.pluginsList' },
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

// librería a la que pertenece la ruta actual (si tiene libId): el toolbar
// muestra su CATEGORÍA («Series»/«Películas», traducida) desde el primer
// fotograma — el nombre de la fuente va en el badge y los detalles, no aquí.
// Así un episodio bajo /movie/… dice «Series» ya, sin esperar a la ficha.
// Si la librería aún no está en la caché (recién creada, carga fría), se
// refresca
const routeLib = computed(() => {
  void route.fullPath
  return libraryOf(route.params.libId)
})
const routeLibTitle = computed(() =>
  routeLib.value ? t(routeLib.value.kind === 'show' ? 'nav.shows' : 'nav.movies') : '')
watch(() => route.params.libId, (id) => {
  if (id && !libraryOf(id)) loadLibraries(true).catch(() => {})
}, { immediate: true })

// La miga nunca se herda: cada cambio de ruta parte de cero y la vista
// entrante la pone si la tiene (las que la fijan lo hacen tras su fetch,
// que siempre llega después de este reset). Es la garantía de que el
// toolbar apunta SIEMPRE a donde estás, aunque alguna vista se despiste
// limpiando o llegue un fetch tarde de la página anterior.
watch(() => route.fullPath, () => {
  crumbs.value = []
  toolbarCrumb.value = ''
})

const toolbarIcon = computed(() =>
  icons[toolbarIconOverride.value
        || (routeLib.value
            ? (routeLib.value.kind === 'show' ? 'tv-minimal' : 'clapperboard')
            : '')
        || route.meta.lucide])

// barra inferior de móvil: los destinos principales (como MA en móvil)
const mobileNav = computed(() => [
  { to: '/', icon: 'compass', title: t('nav.discover') },
  { to: '/search', icon: 'search', title: t('nav.search') },
  { to: '/browse', icon: 'folder', title: t('nav.browse') },
  { to: '/movies', icon: 'clapperboard', title: t('nav.movies') },
])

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
const EDIT_KEY = 'vass-sidebar'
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
    <!-- en escritorio el modelo va forzado a true: el drawer es permanente y
         el click de las entradas pone drawer=false para cerrar el overlay en
         móvil; si eso mandara aquí, el sidebar desaparecería sin forma de
         reabrirlo -->
    <v-navigation-drawer :model-value="smAndDown ? drawer : true"
                         @update:model-value="drawer = $event"
                         :temporary="smAndDown" :permanent="!smAndDown"
                         :rail="rail" :rail-width="48" :scrim="true"
                         width="256" class="vass-drawer">
      <!-- .sidebar-header de MA: logo 30 + título 1.2rem/700 -->
      <div class="sidebar-header" :class="{ 'is-rail': rail && !smAndDown }"
           @click="router.push('/'); drawer = false">
        <VassLogo :size="30" />
        <div v-if="!rail || smAndDown" class="sidebar-header-title">{{ t('app.name') }}</div>
      </div>

      <!-- SidebarGroup p-2 · label h-8 12px/500/70% · menu gap-4px ·
           button 36px p-2 gap-8 text-14 radius-6 icono 16 -->
      <div class="sidebar-groups">
        <div v-for="section in visibleSections()" :key="section.label" class="group"
             :class="{ 'is-rail': rail && !smAndDown }">
          <div v-if="!rail || smAndDown" class="group-label">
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
          <div class="menu" :class="{ 'is-rail': rail && !smAndDown }">
            <router-link v-for="item in section.items" :key="item.to" :to="item.to"
                         custom v-slot="{ navigate }">
              <v-tooltip :text="itemLabel(item)" :disabled="!(rail && !smAndDown) || editMode"
                         location="right">
                <template #activator="{ props: tip }">
                  <div v-bind="tip" class="menu-btn"
                       :class="{ active: isActive(item.to) && !editMode,
                                 'edit-hidden': editMode && itemCfg(item.to).hidden }"
                       @click="editMode || (navigate(), drawer = false)">
                    <component :is="icons[item.icon]" :size="16" />
                    <span v-if="!rail || smAndDown" class="menu-label">{{ itemLabel(item) }}</span>
                    <span v-if="item.badge && (!rail || smAndDown) && !editMode" class="menu-shortcut">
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
          <div v-if="currentTask" class="d-flex align-center bg-primary text-white"
               :class="rail && !smAndDown ? 'justify-center' : 'pl-4 pr-2'"
               style="gap: 8px; height: 32px; margin: 4px 10px; border-radius: 8px">
            <v-progress-circular indeterminate :size="14" :width="2.5" color="white" />
            <span v-if="!rail || smAndDown" class="text-caption text-truncate"
                  style="color: #fff">
              {{ currentTask.label }}
            </span>
          </div>
          <div v-if="!smAndDown" class="d-flex" :class="rail ? 'justify-center' : 'justify-end pr-3'">
            <v-btn icon variant="text" size="x-small" @click="rail = !rail">
              <v-icon size="20">mdi-dock-left</v-icon>
            </v-btn>
          </div>
          <div class="d-flex align-center" :class="rail && !smAndDown ? 'justify-center' : 'pl-4 pr-2'">
            <!-- rail: el avatar se centra y abre el menú él solo -->
            <v-menu v-if="rail && !smAndDown" v-model="menu" location="top" offset="8">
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
                <div class="text-truncate" style="font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62)">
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

    <v-main class="vass-main">
      <!-- Toolbar de MA: 55px sticky, icono 20 + título 1rem/500 + subtítulo.
           Vive dentro de v-main para heredar el offset del drawer -->
      <div class="vass-toolbar">
        <v-btn v-if="smAndDown" icon="mdi-menu" variant="text"
               :title="t('nav.menu')" @click="drawer = true" />
        <component :is="toolbarIcon" v-else-if="toolbarIcon" :size="20" />
        <div class="vass-toolbar-heading">
          <span class="vass-toolbar-title">{{ toolbarTitle || routeLibTitle || t($route.meta.titleKey || 'app.name') }}</span>
          <!-- miga de pan navegable (Series → Nombre → Temporada) -->
          <span v-if="crumbs.length" class="vass-toolbar-sub vass-crumbs">
            <template v-for="(cr, i) in crumbs" :key="i">
              <span v-if="i" class="crumb-sep">›</span>
              <span :class="cr.to ? 'crumb crumb-link' : 'crumb'"
                    @click="cr.to && router.push(cr.to)">{{ cr.title }}</span>
            </template>
          </span>
          <span v-else-if="$route.meta.subKey || toolbarCrumb" class="vass-toolbar-sub">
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
            <template v-for="it in toolbarMenu.items" :key="it.label">
              <!-- item con children → submenú (estilo MA) -->
              <v-menu v-if="it.children" :offset="0" location="end"
                      open-on-hover :close-delay="150">
                <template #activator="{ props: cprops }">
                  <v-list-item v-bind="cprops">
                    <template #prepend>
                      <v-icon size="18">{{ it.icon }}</v-icon>
                    </template>
                    <v-list-item-title>{{ it.label }}</v-list-item-title>
                    <template #append>
                      <v-icon size="16">mdi-chevron-right</v-icon>
                    </template>
                  </v-list-item>
                </template>
                <v-list density="compact" min-width="200" max-height="420"
                        class="py-1" style="overflow-y: auto">
                  <v-list-item v-for="c in it.children" :key="c.label"
                               @click="c.onClick()">
                    <v-list-item-title>{{ c.label }}</v-list-item-title>
                    <template v-if="c.checked" #append>
                      <v-icon size="16" color="primary">mdi-check</v-icon>
                    </template>
                  </v-list-item>
                </v-list>
              </v-menu>
              <v-list-item v-else @click="it.onClick()">
                <template #prepend>
                  <v-icon size="18">{{ it.icon }}</v-icon>
                </template>
                <v-list-item-title>{{ it.label }}</v-list-item-title>
                <template v-if="it.checked" #append>
                  <v-icon size="16" color="primary">mdi-check</v-icon>
                </template>
              </v-list-item>
            </template>
          </v-list>
        </v-menu>
      </div>
      <v-container class="py-4 w-100" fluid>
        <router-view />
      </v-container>

      <!-- barra de reproducción única (web + externos), fija abajo -->
      <PlayerBar />

      <!-- navegación inferior de móvil; la barra de reproducción sube por
           encima de ella (ver PlayerBar) -->
      <nav v-if="smAndDown" class="vass-bottomnav">
        <router-link v-for="it in mobileNav" :key="it.to" :to="it.to"
                     class="bn-item" :class="{ active: isActive(it.to) }">
          <component :is="icons[it.icon]" :size="20" />
          <span>{{ it.title }}</span>
        </router-link>
        <div class="bn-item" :class="{ active: isActive('/settings') }"
             @click="drawer = true">
          <EllipsisVertical :size="20" />
          <span>{{ t('nav.more') }}</span>
        </div>
      </nav>
    </v-main>

    <!-- Diálogo: renombrar sección -->
    <v-dialog v-model="renameDialog" max-width="380">
      <v-card variant="flat" color="surface" class="pa-2">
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
  <div v-if="toastText" class="vass-toast">{{ toastText }}</div>
</template>

<style scoped>
/* Valores box-model idénticos al CSS real de Music Assistant */
/* Vuetify pone a v-layout overflow:hidden inline: eso lo convierte en
   contenedor de scroll de los descendientes y rompe el sticky del toolbar
   (la barra se iba con el scroll). Con el drawer ya fixed no lo necesitamos */
.v-layout {
  overflow: visible !important;
}
.vass-drawer {
  background: rgb(var(--v-theme-surface)) !important;
  border-right: 1px solid rgba(var(--v-theme-on-surface), 0.12);
  /* Vuetify deja el drawer en absolute cuando el v-layout está anidado
     dentro de v-app (rootZIndex != raíz): con la página larga el drawer
     vivía en el documento y se iba con el scroll. Fixed = siempre fijo */
  position: fixed !important;
  top: 0 !important;
  /* la barra del minireproductor cruza todo el ancho: el drawer termina
     justo por encima de ella (como en MA), así el menú de usuario se ve */
  height: calc(100vh - 80px) !important;
  max-height: calc(100vh - 80px) !important;
}
/* el contenido de la página idem: nada queda oculto tras la barra */
.vass-main {
  padding-bottom: 80px !important;
}
/* en móvil: drawer sin offset permanente (overlay) y hueco extra por la
   barra inferior de navegación */
@media (max-width: 959px) {
  .vass-main {
    padding-left: 0 !important;
    padding-bottom: 140px !important;   /* minirepro (64) + bottomnav (56) */
  }
  .vass-drawer {
    height: calc(100vh - 64px) !important;
    max-height: calc(100vh - 64px) !important;
  }
}

.vass-bottomnav {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  height: 56px;
  display: flex;
  align-items: stretch;
  background: rgb(var(--v-theme-surface-variant));
  border-top: 1px solid rgba(var(--v-theme-on-surface), 0.12);
  z-index: 1550;   /* bajo el minireproductor, sobre el contenido */
  padding-bottom: env(safe-area-inset-bottom, 0);
}
.bn-item {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  font-size: 10.5px;
  color: rgba(var(--v-theme-on-surface), 0.62);
  text-decoration: none;
  cursor: pointer;
  -webkit-tap-highlight-color: transparent;
}
.bn-item.active { color: #03a9f4; }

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
  color: rgba(var(--v-theme-on-surface), 0.7);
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
  color: rgba(var(--v-theme-on-surface), 0.85);
  text-decoration: none;
  cursor: pointer;
  transition: background-color 0.15s;
}
.menu-btn:hover,
.menu-btn.active {
  background: rgba(var(--v-theme-on-surface), 0.12);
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
  color: rgba(var(--v-theme-on-surface), 0.62);
}
/* modo rail: botón 32px centrado (shadcn icon-mode: size-8 p-2) */
:global(.v-navigation-drawer--rail) .menu-btn {
  width: 32px;
  margin: 0 auto;
}

.vass-toolbar {
  height: 55px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 0 20px;
  border-bottom: 1px solid rgba(var(--v-theme-on-surface), 0.15);
  background: rgb(var(--v-theme-background));
  /* fijo arriba: al hacer scroll el contenido pasa por debajo */
  position: sticky;
  top: 0;
  z-index: 4;
}
.vass-toolbar-heading {
  display: flex;
  flex-direction: column;
  line-height: 1.2;
}
.vass-toolbar-title {
  font-size: 1rem;
  font-weight: 500;
}
.vass-toolbar-sub {
  font-size: 0.7rem;
  color: rgba(var(--v-theme-on-surface), 0.62);
}
/* miga de pan del toolbar: tramos clicables separados por › */
.vass-crumbs { display: inline-flex; align-items: center; flex-wrap: wrap; }
.crumb-link { cursor: pointer; }
.crumb-link:hover { color: rgba(var(--v-theme-on-surface), 0.85); text-decoration: underline; }
.crumb-sep { margin: 0 6px; opacity: 0.45; }
.vass-toast {
  position: fixed;
  left: 50%;
  bottom: 96px;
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
