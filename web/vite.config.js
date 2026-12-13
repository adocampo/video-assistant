import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// The build goes to vass/static: FastAPI itself serves the SPA (same origin,
// no CORS). In dev, the proxy forwards API and transcode to the local backend.
export default defineConfig({
  plugins: [vue()],
  build: {
    outDir: '../vass/static',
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
