import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// El build va a va/static: el propio FastAPI sirve la SPA (mismo origen,
// sin CORS). En dev, el proxy redirige API y transcode al backend local.
export default defineConfig({
  plugins: [vue()],
  build: {
    outDir: '../va/static',
    emptyOutDir: true,
  },
  server: {
    proxy: {
      '/api': 'http://localhost:8098',
      '/health': 'http://localhost:8098',
      '/transcode': 'http://localhost:8098',
    },
  },
})
