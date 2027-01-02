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
import { loadUserPrefs } from '../lib/prefs'
import { loadLibraries, libraryOf } from '../lib/libraries'
import { primePluginIcons } from '../lib/plugins'
import { pluginNavItems } from '../lib/pluginhub'
import PlayerBar from '../components/PlayerBar.vue'
import CommandPalette from '../components/CommandPalette.vue'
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
// on mobile the drawer becomes an overlay (temporary) and the bottom bar appears
const drawer = ref(false)
// the toolbar's three-dot menu: on touch there is no hover to raise a
// submenu, so the children drill in place (tap «Sort options» → the list
// becomes the sort options, ‹ goes back). Desktop keeps the hover flyout.
const touchDev = window.matchMedia('(hover: none)').matches
const menuOpen = ref(false)
const subOpen = ref(null)
function menuTap(it) {
  if (touchDev && it.children) { subOpen.value = it; return }
  menuOpen.value = false
  it.onClick()
}
function menuChildTap(c) {
  menuOpen.value = false
  subOpen.value = null
  c.onClick()
}
watch(smAndDown, (m) => { if (!m) drawer.value = false })

// global toast: any view can fire it with window.dispatchEvent(
// new CustomEvent('vass:toast', { detail: 'text' }))
const toastText = ref('')
let toastTimer = null
function onVaToast(e) {
  toastText.value = e.detail
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toastText.value = '' }, 3500)
}

// --- the command palette (Ctrl/Cmd+K, or '/' outside a field) --------------
// Global: any view, any focus. The sidebar's «Search Ctrl K» button and the
// mobile search tab open the same window; the palette itself is the component
// (its keyboard model lives in lib/palette.js, tested without a DOM).
const palette = ref(false)
function isTyping(el) {
  return el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA'
                || el.tagName === 'SELECT' || el.isContentEditable)
}
function onHotkey(e) {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    palette.value = !palette.value
  } else if (e.key === '/' && !isTyping(e.target) && !palette.value) {
    e.preventDefault()
    palette.value = true
  }
}

// MA uses lucide in the sidebar; these are the exact common icons
// (compass/search/folder/settings) plus the equivalents for the VASS sections.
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
  loadPrefs()      // audio/subs tracks chosen per item
  loadUserPrefs()  // per-user web-player look (subtitle style) — paints its <style>
  loadSettings()   // e.g. movieDetail decides whether the movie opens as a page or a popup
  loadLibraries().catch(() => {})   // the toolbar wants the library name right away
  loadPluginNav()  // the Plugins group: one flat entry per declaring plugin
  // ProfileView notifies when the profile changes (avatar, name…)
  window.addEventListener('vass:me', () => refreshMe().catch(() => {}))
  window.addEventListener('vass:toast', onVaToast)
  // long refresh (Plex re-scanning): spinner in the sidebar from
  // any page, not just where it was triggered
  window.addEventListener('vass:busy', (e) => {
    if (e.detail?.on) startTask('refresh', t('shell.refreshing'))
    else endTask('refresh')
  })
  window.addEventListener('keydown', onHotkey)
})
onUnmounted(() => {
  window.removeEventListener('vass:me', refreshMe)
  window.removeEventListener('keydown', onHotkey)
})

async function logout() {
  await api.post('/api/auth/logout').catch(() => {})
  router.push('/login')
}

function isActive(to) {
  return to === '/' ? route.path === '/' : route.path.startsWith(to)
}

// sidebar click: the search entry opens the palette (it IS the search now);
// the rest navigate as always
function onNav(item, navigate) {
  if (editMode.value) return
  if (item.palette) {
    palette.value = true
    drawer.value = false
    return
  }
  navigate()
  drawer.value = false
}

// The Plugins group is built by declaration, not by hand: one flat entry per
// provider that ships sections (YouTube today, Twitch tomorrow), each opening
// its section view directly with the plugin's own art. The old hub row is
// gone — a «Plugins» group holding a «Plugins» row said plugins twice — and
// so are Transcodificación and Home Assistant: both already had their card
// in Ajustes, that's where they live. No declaring plugin: no group.
const pluginNav = ref([])
async function loadPluginNav() {
  try {
    const list = await api.get('/api/plugins')
    primePluginIcons(list)   // the entries and their icons ride one answer
    pluginNav.value = pluginNavItems(list)
  } catch {
    pluginNav.value = []
  }
}

const sections = computed(() => [
  {
    label: 'nav.explore',
    items: [
      { to: '/', icon: 'compass', title: 'nav.discover' },
      { to: '/search', icon: 'search', title: 'nav.search', badge: 'Ctrl K',
        palette: true },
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
  ...(pluginNav.value.length
    ? [{ label: 'nav.plugins', items: pluginNav.value }]
    : []),
  {
    label: 'nav.system',
    items: [
      { to: '/settings', icon: 'settings', title: 'nav.settings' },
    ],
  },
])

// library the current route belongs to (if it has a libId): the toolbar shows
// its CATEGORY ("Series"/"Movies", translated) from the first frame — the
// source name goes in the badge and the details, not here. That way an
// episode under /movie/… already says "Series", without waiting for the detail.
// If the library isn't in the cache yet (just created, cold load), it refreshes
const routeLib = computed(() => {
  void route.fullPath
  return libraryOf(route.params.libId)
})
const routeLibTitle = computed(() =>
  routeLib.value ? t(routeLib.value.kind === 'show' ? 'nav.shows' : 'nav.movies') : '')
watch(() => route.params.libId, (id) => {
  if (id && !libraryOf(id)) loadLibraries(true).catch(() => {})
}, { immediate: true })

// The breadcrumb is never inherited: every route change starts from zero and
// the incoming view sets it if it has one (the ones that set it do so after
// their fetch, which always arrives after this reset). It's the guarantee
// that the toolbar ALWAYS points where you are, even if some view slips up
// cleaning or a late fetch from the previous page arrives.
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

// mobile bottom bar: the main destinations (like MA on mobile)
const mobileNav = computed(() => [
  { to: '/', icon: 'compass', title: t('nav.discover') },
  { to: '/search', icon: 'search', title: t('nav.search'), palette: true },
  { to: '/browse', icon: 'folder', title: t('nav.browse') },
  { to: '/movies', icon: 'clapperboard', title: t('nav.movies') },
])

// "Go up a level": parent of the current route, only if that parent exists as
// a page (sidebar items have no parent, their subpages do)
const parentRoute = computed(() => {
  void route.fullPath // reevaluate on every navigation
  const idx = route.path.lastIndexOf('/')
  if (idx <= 0) return null // root or top level (/something)
  const parent = route.path.slice(0, idx)
  return router.resolve(parent).matched.length ? parent : null
})

// --- sidebar edit mode (like MA's "Edit menu") ---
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
// a dynamic plugin entry carries its label literally (it IS the name); the
// static ones carry an i18n key
function itemLabel(item) { return itemCfg(item.to).title || item.label || t(item.title) }
function sectionLabel(key) { return sectionCfg(key).label || t(key) }

// plugin art that failed to load: the entry falls back to the puzzle glyph
const brokenIcon = ref(new Set())

function visibleSections() {
  return sections.value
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
    <!-- on desktop the model is forced to true: the drawer is permanent and
         clicking entries sets drawer=false to close the overlay on mobile;
         if that ruled here, the sidebar would disappear with no way to
         reopen it -->
    <v-navigation-drawer :model-value="smAndDown ? drawer : true"
                         @update:model-value="drawer = $event"
                         :temporary="smAndDown" :permanent="!smAndDown"
                         :rail="rail" :rail-width="48" :scrim="true"
                         width="256" class="vass-drawer">
      <!-- MA's .sidebar-header: logo 30 + title 1.2rem/700 -->
      <div class="sidebar-header" :class="{ 'is-rail': rail && !smAndDown }"
           @click="router.push('/'); drawer = false">
        <VassLogo :size="30" />
        <div v-if="!rail || smAndDown" class="sidebar-header-title">{{ t('app.name') }}</div>
      </div>

      <!-- SidebarGroup p-2 · label h-8 12px/500/70% · menu gap-4px ·
           button 36px p-2 gap-8 text-14 radius-6 icon 16 -->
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
                       @click="onNav(item, navigate)">
                    <img v-if="item.img && !brokenIcon.has(item.to)" :src="item.img"
                         class="menu-img" alt="" @error="brokenIcon.add(item.to)" />
                    <component v-else :is="icons[item.icon]" :size="16" />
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
            <!-- rail: the avatar centers itself and opens the menu by itself -->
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
      <!-- MA's toolbar: 55px sticky, icon 20 + title 1rem/500 + subtitle.
           It lives inside v-main to inherit the drawer's offset -->
      <div class="vass-toolbar">
        <v-btn v-if="smAndDown" icon="mdi-menu" variant="text"
               :title="t('nav.menu')" @click="drawer = true" />
        <component :is="toolbarIcon" v-else-if="toolbarIcon" :size="20" />
        <div class="vass-toolbar-heading">
          <span class="vass-toolbar-title">{{ toolbarTitle || routeLibTitle || t($route.meta.titleKey || 'app.name') }}</span>
          <!-- navigable breadcrumb (Series → Name → Season) -->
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
        <v-menu v-if="toolbarMenu" v-model="menuOpen" :offset="8" location="bottom end"
                :close-on-content-click="false"
                @update:model-value="(v) => { if (!v) subOpen = null }">
          <template #activator="{ props }">
            <v-btn v-bind="props" icon variant="text">
              <v-icon>mdi-dots-vertical</v-icon>
            </v-btn>
          </template>
          <!-- touch drill-in: the submenu replaces the list in place -->
          <v-list v-if="touchDev && subOpen" density="compact" min-width="240" class="py-1">
            <v-list-item @click="subOpen = null">
              <template #prepend><v-icon size="18">mdi-arrow-left</v-icon></template>
              <v-list-item-title class="text-medium-emphasis">{{ subOpen.label }}</v-list-item-title>
            </v-list-item>
            <v-divider class="my-1" />
            <v-list-item v-for="c in subOpen.children" :key="c.label"
                         @click="menuChildTap(c)">
              <v-list-item-title>{{ c.label }}</v-list-item-title>
              <template v-if="c.checked" #append>
                <v-icon size="16" color="primary">mdi-check</v-icon>
              </template>
            </v-list-item>
          </v-list>
          <v-list v-else density="compact" min-width="240" class="py-1">
            <template v-for="it in toolbarMenu.items" :key="it.label">
              <!-- desktop: item with children → hover submenu (MA style) -->
              <v-menu v-if="it.children && !touchDev" :offset="0" location="end"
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
                               @click="menuChildTap(c)">
                    <v-list-item-title>{{ c.label }}</v-list-item-title>
                    <template v-if="c.checked" #append>
                      <v-icon size="16" color="primary">mdi-check</v-icon>
                    </template>
                  </v-list-item>
                </v-list>
              </v-menu>
              <v-list-item v-else @click="menuTap(it)">
                <template #prepend>
                  <v-icon size="18">{{ it.icon }}</v-icon>
                </template>
                <v-list-item-title>{{ it.label }}</v-list-item-title>
                <template v-if="it.checked" #append>
                  <v-icon size="16" color="primary">mdi-check</v-icon>
                </template>
                <template v-else-if="touchDev && it.children" #append>
                  <v-icon size="16">mdi-chevron-right</v-icon>
                </template>
              </v-list-item>
            </template>
          </v-list>
        </v-menu>
      </div>
      <v-container class="py-4 w-100" fluid>
        <router-view />
      </v-container>

      <!-- single playback bar (web + external), fixed at the bottom -->
      <PlayerBar />

      <!-- mobile bottom navigation; the playback bar sits above it
           (see PlayerBar) -->
      <nav v-if="smAndDown" class="vass-bottomnav">
        <template v-for="it in mobileNav" :key="it.to">
          <!-- the search tab opens the palette, same as the sidebar entry -->
          <div v-if="it.palette" class="bn-item" @click="palette = true">
            <component :is="icons[it.icon]" :size="20" />
            <span>{{ it.title }}</span>
          </div>
          <router-link v-else :to="it.to"
                       class="bn-item" :class="{ active: isActive(it.to) }">
            <component :is="icons[it.icon]" :size="20" />
            <span>{{ it.title }}</span>
          </router-link>
        </template>
        <div class="bn-item" :class="{ active: isActive('/settings') }"
             @click="drawer = true">
          <EllipsisVertical :size="20" />
          <span>{{ t('nav.more') }}</span>
        </div>
      </nav>
    </v-main>

    <!-- Dialog: rename section -->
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

  <!-- the command palette: above everything, keyboard-first -->
  <CommandPalette v-model:open="palette" />

  <!-- MA-style global toast (notifies about playback when dialogs close) -->
  <div v-if="toastText" class="vass-toast">{{ toastText }}</div>
</template>

<style scoped>
/* Box-model values identical to Music Assistant's real CSS */
/* Vuetify puts overflow:hidden inline on v-layout: that turns it into a
   scroll container for descendants and breaks the toolbar's sticky
   (the bar used to go away with the scroll). With the drawer already
   fixed we don't need it */
.v-layout {
  overflow: visible !important;
}
.vass-drawer {
  background: rgb(var(--v-theme-surface)) !important;
  border-right: 1px solid rgba(var(--v-theme-on-surface), 0.12);
  /* Vuetify leaves the drawer absolute when the v-layout is nested
     inside v-app (rootZIndex != root): on a long page the drawer lived
     in the document and went away with the scroll. Fixed = always fixed */
  position: fixed !important;
  top: 0 !important;
  /* the mini-player bar crosses the full width: the drawer ends right
     above it (like on MA), so the user menu stays visible */
  height: calc(100vh - 80px) !important;
  max-height: calc(100vh - 80px) !important;
}
/* the page content likewise: nothing stays hidden behind the bar */
.vass-main {
  padding-bottom: 80px !important;
}
/* on mobile: drawer without permanent offset (overlay) and extra room for
   the bottom navigation bar */
@media (max-width: 959px) {
  .vass-main {
    padding-left: 0 !important;
    padding-bottom: 140px !important;   /* mini-player (64) + bottomnav (56) */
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
  z-index: 1550;   /* below the mini-player, above the content */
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
/* edit mode: actions on the right and hidden elements struck through */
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
/* in rail there's no room for the labels: groups stay tight */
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
/* plugin art rides the same 16px slot as the lucide glyphs */
.menu-btn img.menu-img {
  width: 16px; height: 16px; border-radius: 3px;
  object-fit: cover; flex: none;
}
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
/* rail mode: 32px centered button (shadcn icon-mode: size-8 p-2) */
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
  /* fixed on top: when scrolling, the content passes underneath */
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
/* toolbar breadcrumb: clickable segments separated by › */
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
