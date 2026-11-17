import { createRouter, createWebHistory } from 'vue-router'
import { api } from './lib/api'
import ShellView from './views/ShellView.vue'
import DiscoverView from './views/DiscoverView.vue'
import LoginView from './views/LoginView.vue'
import SetupView from './views/SetupView.vue'
import PlaceholderView from './views/PlaceholderView.vue'
import SettingsHubView from './views/SettingsHubView.vue'
import ProfileView from './views/ProfileView.vue'
import SettingsInterfaceView from './views/SettingsInterfaceView.vue'
import SettingsSystemView from './views/SettingsSystemView.vue'
import SettingsUsersView from './views/SettingsUsersView.vue'
import SettingsAboutView from './views/SettingsAboutView.vue'
import TranscodeView from './views/TranscodeView.vue'
import HaStatusView from './views/HaStatusView.vue'

const routes = [
  { path: '/login', component: LoginView, meta: { public: true } },
  { path: '/setup', component: SetupView, meta: { public: true } },
  {
    path: '/',
    component: ShellView,
    children: [
      { path: '', component: DiscoverView,
        meta: { icon: 'mdi-compass-outline', lucide: 'compass', titleKey: 'nav.discover' } },
      { path: 'search', component: PlaceholderView, props: { k: 'search' },
        meta: { icon: 'mdi-magnify', lucide: 'search', titleKey: 'nav.search' } },
      { path: 'browse', component: PlaceholderView, props: { k: 'browse' },
        meta: { icon: 'mdi-folder-outline', lucide: 'folder', titleKey: 'nav.browse' } },
      { path: 'library/movies', component: PlaceholderView, props: { k: 'movies' },
        meta: { icon: 'mdi-movie-open-outline', lucide: 'clapperboard', titleKey: 'nav.movies' } },
      { path: 'library/shows', component: PlaceholderView, props: { k: 'shows' },
        meta: { icon: 'mdi-television-classic', lucide: 'tv-minimal', titleKey: 'nav.shows' } },
      { path: 'library/libraries', component: PlaceholderView, props: { k: 'libraries' },
        meta: { icon: 'mdi-database-outline', lucide: 'database', titleKey: 'nav.libraries' } },
      { path: 'plugins/transcode', component: TranscodeView,
        meta: { icon: 'mdi-memory', lucide: 'cpu', titleKey: 'settings.transcoding.title' } },
      { path: 'plugins/homeassistant', component: HaStatusView,
        meta: { icon: 'mdi-home-automation', lucide: 'house', titleKey: 'settings.homeassistant.title' } },
      { path: 'settings', component: SettingsHubView,
        meta: { icon: 'mdi-cog-outline', lucide: 'settings', titleKey: 'settings.title' } },
      { path: 'profile', component: ProfileView,
        meta: { icon: 'mdi-cog-outline', lucide: 'settings', titleKey: 'settings.title', subKey: 'profile.title' } },
      { path: 'settings/sources', component: PlaceholderView, props: { k: 'sources' },
        meta: { icon: 'mdi-database-import', lucide: 'database', titleKey: 'settings.sources.title' } },
      { path: 'settings/players', component: PlaceholderView, props: { k: 'players' },
        meta: { icon: 'mdi-tune', lucide: 'tv-minimal', titleKey: 'settings.players.title' } },
      { path: 'settings/interface', component: SettingsInterfaceView,
        meta: { icon: 'mdi-palette', lucide: 'palette', titleKey: 'settings.interface.title' } },
      { path: 'settings/users', component: SettingsUsersView,
        meta: { icon: 'mdi-account-group', lucide: 'users', titleKey: 'settings.users.title' } },
      { path: 'settings/system', component: SettingsSystemView,
        meta: { icon: 'mdi-server', lucide: 'server', titleKey: 'settings.system.title' } },
      { path: 'settings/about', component: SettingsAboutView,
        meta: { icon: 'mdi-information', lucide: 'info', titleKey: 'settings.about.title' } },
    ],
  },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach(async (to) => {
  let status
  try {
    status = await api.get('/api/auth/status')
  } catch {
    return true // backend caído: no bloqueamos la navegación
  }
  if (status.needs_setup) return to.path === '/setup' ? true : '/setup'
  if (to.meta.public) {
    if (to.path === '/login') {
      try {
        await api.get('/api/auth/me')
        return '/'
      } catch {
        return true
      }
    }
    return true
  }
  try {
    await api.get('/api/auth/me')
    return true
  } catch {
    return '/login'
  }
})

export default router
