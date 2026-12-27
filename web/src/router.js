import { createRouter, createWebHistory } from 'vue-router'
import { api } from './lib/api'
import ShellView from './views/ShellView.vue'
import DiscoverView from './views/DiscoverView.vue'
import StreamingPopularView from './views/StreamingPopularView.vue'
import LoginView from './views/LoginView.vue'
import SetupView from './views/SetupView.vue'
import PlaceholderView from './views/PlaceholderView.vue'
import SettingsHubView from './views/SettingsHubView.vue'
import SourcesView from './views/SourcesView.vue'
import SourcesHubView from './views/SourcesHubView.vue'
import SourceDetailView from './views/SourceDetailView.vue'
import MediaListView from './views/MediaListView.vue'
import MovieDetailView from './views/MovieDetailView.vue'
import TmdbDetailView from './views/TmdbDetailView.vue'
import PersonDetailView from './views/PersonDetailView.vue'
import SeriesDetailView from './views/SeriesDetailView.vue'
import SeasonView from './views/SeasonView.vue'
import BrowseView from './views/BrowseView.vue'
import FsBrowseView from './views/FsBrowseView.vue'
import DarrBrowseView from './views/DarrBrowseView.vue'
import PluginBrowseView from './views/PluginBrowseView.vue'
import PluginDetailView from './views/PluginDetailView.vue'
import TVGuideView from './views/TVGuideView.vue'
import GuideView from './views/GuideView.vue'
import SearchView from './views/SearchView.vue'
import AiringDetailView from './views/AiringDetailView.vue'
import PlayersView from './views/PlayersView.vue'
import LibrariesView from './views/LibrariesView.vue'
import ProfileView from './views/ProfileView.vue'
import SettingsInterfaceView from './views/SettingsInterfaceView.vue'
import SettingsSystemView from './views/SettingsSystemView.vue'
import SettingsPlaybackView from './views/SettingsPlaybackView.vue'
import SettingsTvView from './views/SettingsTvView.vue'
import SettingsExternalView from './views/SettingsExternalView.vue'
import SettingsMatchingView from './views/SettingsMatchingView.vue'
import SettingsUsersView from './views/SettingsUsersView.vue'
import SettingsPluginsView from './views/SettingsPluginsView.vue'
import PluginConfigView from './views/PluginConfigView.vue'
import SettingsAboutView from './views/SettingsAboutView.vue'
import TranscodeView from './views/TranscodeView.vue'
import HaStatusView from './views/HaStatusView.vue'
import PluginRedirectView from './views/PluginRedirectView.vue'
import PluginSectionView from './views/PluginSectionView.vue'

const routes = [
  { path: '/login', component: LoginView, meta: { public: true } },
  { path: '/setup', component: SetupView, meta: { public: true } },
  {
    path: '/',
    component: ShellView,
    children: [
      { path: '', component: DiscoverView,
        meta: { icon: 'mdi-compass-outline', lucide: 'compass', titleKey: 'nav.discover' } },
      // the «Ver más» grid behind the streaming row: every showcase, deeper
      { path: 'discover/plugins', component: StreamingPopularView,
        meta: { icon: 'mdi-postage-stamp', lucide: 'sticker', titleKey: 'discover.seeAllTitle' } },
      { path: 'search', component: SearchView,
        meta: { icon: 'mdi-magnify', lucide: 'search', titleKey: 'nav.search' } },
      { path: 'browse', component: BrowseView,
        meta: { icon: 'mdi-folder-outline', lucide: 'folder', titleKey: 'nav.browse' } },
      { path: 'browse/fs/:srcId', component: FsBrowseView,
        meta: { icon: 'mdi-folder-outline', lucide: 'folder', titleKey: 'nav.browse' } },
      { path: 'browse/fs/:srcId/:rest*', component: FsBrowseView,
        meta: { icon: 'mdi-folder-outline', lucide: 'folder', titleKey: 'nav.browse' } },
      { path: 'browse/darr/:srcId', component: DarrBrowseView,
        meta: { icon: 'mdi-folder-outline', lucide: 'folder', titleKey: 'nav.browse' } },
      { path: 'browse/plugin/:provider', component: PluginBrowseView,
        meta: { icon: 'mdi-puzzle-outline', lucide: 'puzzle', titleKey: 'nav.browse' } },
      { path: 'browse/darr/:srcId/guide', component: GuideView,
        meta: { icon: 'mdi-calendar-clock', lucide: 'folder', titleKey: 'guide.title' } },
      { path: 'browse/:libId', component: BrowseView,
        meta: { icon: 'mdi-folder-outline', lucide: 'folder', titleKey: 'nav.browse' } },
      { path: 'browse/:libId/:key', component: BrowseView,
        meta: { icon: 'mdi-folder-outline', lucide: 'folder', titleKey: 'nav.browse' } },
      { path: 'browse/:libId/:key/:key2', component: BrowseView,
        meta: { icon: 'mdi-folder-outline', lucide: 'folder', titleKey: 'nav.browse' } },
      // MA-style catalog: Movies (detail in a dialog) and Series
      // (list → detail → season)
      { path: 'library/movies', redirect: '/movies' },
      { path: 'movies', component: MediaListView, props: { kind: 'movie' },
        meta: { icon: 'mdi-movie-open-outline', lucide: 'clapperboard', titleKey: 'nav.movies' } },
      // Full-screen movie detail page (global movieDetail setting)
      { path: 'movie/:libId/:ratingKey', component: MovieDetailView,
        meta: { icon: 'mdi-movie-open-outline', lucide: 'clapperboard', titleKey: 'nav.movies' } },
      // Full-screen plugin item detail page (same setting); the ref travels
      // in the query — it may contain colons (vod:…), not in the path
      { path: 'plugin-ficha/:pluginId/:provider', component: PluginDetailView,
        meta: { icon: 'mdi-puzzle-outline', lucide: 'puzzle', titleKey: 'nav.browse' } },
      { path: 'library/shows', redirect: '/series' },
      { path: 'series', component: MediaListView, props: { kind: 'show' },
        meta: { icon: 'mdi-television-classic', lucide: 'tv-minimal', titleKey: 'nav.shows' } },
      { path: 'tv', component: TVGuideView,
        meta: { icon: 'mdi-television-play', lucide: 'tv', titleKey: 'nav.tv' } },
      { path: 'series/:libId/:showKey', component: SeriesDetailView, props: true,
        meta: { icon: 'mdi-television-classic', lucide: 'tv-minimal', titleKey: 'nav.shows' } },
      { path: 'series/:libId/:showKey/season/:seasonKey', component: SeasonView, props: true,
        meta: { icon: 'mdi-television-classic', lucide: 'tv-minimal', titleKey: 'nav.shows' } },
      // TMDB detail for content you don't own yet (relations → request via Seerr)
      { path: 'tmdb/:kind/:tmdbId', component: TmdbDetailView,
        meta: { icon: 'mdi-information-outline', lucide: 'info', titleKey: 'nav.discover' } },
      // The card a cast face opens: person + filmography marked against the libraries
      { path: 'person/:tmdbId', component: PersonDetailView,
        meta: { icon: 'mdi-account-circle-outline', lucide: 'user', titleKey: 'person.title' } },
      // Detail for a guide airing (channel + when + TMDB if known)
      { path: 'airing/:srcId/:channelId/:start', component: AiringDetailView,
        meta: { icon: 'mdi-television-classic', lucide: 'tv-minimal', titleKey: 'guide.title' } },
      { path: 'library/libraries', component: LibrariesView,
        meta: { icon: 'mdi-database-outline', lucide: 'database', titleKey: 'nav.libraries' } },
      // The Plugins tab is no longer a card view: the sidebar lists each
      // plugin directly and its tabbed view is the root (the plugin is the
      // parent, owner 19-dic). /plugins only survives as the door for old
      // links — it lands on the first declared plugin's tabs. Management
      // lives in /settings/plugins
      { path: 'plugins', component: PluginRedirectView,
        meta: { icon: 'mdi-puzzle-outline', lucide: 'puzzle', titleKey: 'nav.plugins' } },
      { path: 'plugins/:pluginId/:provider', component: PluginSectionView,
        meta: { icon: 'mdi-puzzle-outline', lucide: 'puzzle', titleKey: 'nav.plugins' } },
      { path: 'plugins/transcode', component: TranscodeView,
        meta: { icon: 'mdi-memory', lucide: 'cpu', titleKey: 'settings.transcoding.title' } },
      { path: 'plugins/homeassistant', component: HaStatusView,
        meta: { icon: 'mdi-home-automation', lucide: 'house', titleKey: 'settings.homeassistant.title' } },
      { path: 'settings', component: SettingsHubView,
        meta: { icon: 'mdi-cog-outline', lucide: 'settings', titleKey: 'settings.title' } },
      { path: 'profile', component: ProfileView,
        meta: { icon: 'mdi-cog-outline', lucide: 'settings', titleKey: 'settings.title', subKey: 'profile.title' } },
      { path: 'settings/sources', component: SourcesHubView,
        meta: { icon: 'mdi-database-import', lucide: 'database', titleKey: 'settings.sources.title' } },
      { path: 'settings/sources/plex', component: SourcesView,
        meta: { icon: 'mdi-plex', lucide: 'database', titleKey: 'settings.sources.title', subKey: 'sourcesHub.kinds.plex' } },
      { path: 'settings/sources/:srcId', component: SourceDetailView,
        meta: { icon: 'mdi-database-import', lucide: 'database', titleKey: 'settings.sources.title' } },
      { path: 'settings/players', component: PlayersView,
        meta: { icon: 'mdi-tune', lucide: 'tv-minimal', titleKey: 'settings.players.title' } },
      { path: 'settings/interface', component: SettingsInterfaceView,
        meta: { icon: 'mdi-palette', lucide: 'palette', titleKey: 'settings.interface.title' } },
      { path: 'settings/users', component: SettingsUsersView,
        meta: { icon: 'mdi-account-group', lucide: 'users', titleKey: 'settings.users.title' } },
      // Ajustes → Plugins: the management that left the Plugins tab (the tab
      // is a hub of what plugins offer now); each plugin gets its own
      // configuration page (schema form, session, providers, switch)
      { path: 'settings/plugins', component: SettingsPluginsView,
        meta: { icon: 'mdi-puzzle-outline', lucide: 'puzzle', titleKey: 'settings.plugins.title' } },
      { path: 'settings/plugins/:pluginId', component: PluginConfigView,
        meta: { icon: 'mdi-puzzle-outline', lucide: 'puzzle', titleKey: 'settings.plugins.title' } },
      { path: 'settings/system', component: SettingsSystemView,
        meta: { icon: 'mdi-server', lucide: 'server', titleKey: 'settings.system.title' } },
      { path: 'settings/system/playback', component: SettingsPlaybackView,
        meta: { icon: 'mdi-server', lucide: 'server', titleKey: 'settings.system.title' } },
      { path: 'settings/system/tv', component: SettingsTvView,
        meta: { icon: 'mdi-server', lucide: 'server', titleKey: 'settings.system.title' } },
      { path: 'settings/system/external', component: SettingsExternalView,
        meta: { icon: 'mdi-server', lucide: 'server', titleKey: 'settings.system.title' } },
      { path: 'settings/system/matching', component: SettingsMatchingView,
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
    return true // backend down: don't block navigation
  }
  if (status.needs_setup) return to.path === '/setup' ? true : '/setup'
  // /setup has done its job: unpublished; anyone asking for it goes to login
  if (to.path === '/setup') return '/login'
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
