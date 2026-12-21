import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'node:url'

// The build goes to vass/static: FastAPI itself serves the SPA (same origin,
// no CORS). Two entries: the SPA (index.html) and the tiny embedded player
// page (player.html, served by the core at /player/demo). In dev, the proxy
// forwards API, transcode and the reserved /player routes to the local backend.
export default defineConfig({
  plugins: [vue()],
  build: {
    outDir: '../vass/static',
    emptyOutDir: true,
    rollupOptions: {
      input: {
        main: fileURLToPath(new URL('index.html', import.meta.url)),
        player: fileURLToPath(new URL('player.html', import.meta.url)),
      },
    },
  },
  server: {
    proxy: {
      '/api': 'http://localhost:8098',
      '/health': 'http://localhost:8098',
      '/transcode': 'http://localhost:8098',
      '/player': 'http://localhost:8098',
    },
  },
})
