import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'node:url'

// Prime Video hands Widevine keys marked output-restricted that Chrome's L3
// CDM decrypts anyway (proven 29-dic: Amazon's own player plays with them,
// handoff or no handoff); Shaka refuses to even try (error 4012). This build
// patch makes Shaka's restricted-status list runtime-switchable: the web
// player flips window.__vassTolerateOutputRestricted for licensors that
// declare the tolerance (read per check — the module loads once).
const shakaOutputRestricted = {
  name: 'shaka-tolerate-output-restricted',
  transform(code, id) {
    if (!id.includes('shaka-player')) return null
    const m = code.match(/var (\w+)=\["output-restricted","internal-error"\]/)
    if (!m) return null
    const v = m[1]
    return code.replaceAll(
      `${v}.includes(`,
      `(window.__vassTolerateOutputRestricted?["internal-error"]:${v}).includes(`)
  },
}

// The build goes to vass/static: FastAPI itself serves the SPA (same origin,
// no CORS). Two entries: the SPA (index.html) and the tiny embedded player
// page (player.html, served by the core at /player/demo). In dev, the proxy
// forwards API, transcode and the reserved /player routes to the local backend.
export default defineConfig({
  plugins: [vue(), shakaOutputRestricted],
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
