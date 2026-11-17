import { createRouter, createWebHistory } from 'vue-router'
import { api } from './lib/api'
import ShellView from './views/ShellView.vue'
import HomeView from './views/HomeView.vue'
import LoginView from './views/LoginView.vue'
import SetupView from './views/SetupView.vue'
import PlaceholderView from './views/PlaceholderView.vue'

const routes = [
  { path: '/login', component: LoginView, meta: { public: true } },
  { path: '/setup', component: SetupView, meta: { public: true } },
  {
    path: '/',
    component: ShellView,
    children: [
      { path: '', component: HomeView },
      {
        path: 'fuentes',
        component: PlaceholderView,
        props: {
          title: 'Fuentes',
          icon: 'mdi-video-input-component',
          text: 'Conexión con Plex (Sign in with Plex) y sus librerías. Llega en F1.',
        },
      },
      {
        path: 'stream',
        component: PlaceholderView,
        props: {
          title: 'Stream',
          icon: 'mdi-filmstrip',
          text: 'Catálogo de las librerías añadidas: navegar, elegir audio y subtítulos, lanzar al reproductor. Llega en F1–F2.',
        },
      },
      {
        path: 'reproductores',
        component: PlaceholderView,
        props: {
          title: 'Reproductores',
          icon: 'mdi-television-classic',
          text: 'TECHO5 (hardcodeado) y el navegador como reproductor. Llega en F2–F3.',
        },
      },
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
