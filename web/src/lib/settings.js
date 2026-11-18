import { ref } from 'vue'
import { api } from './api'

// Ajustes globales del servidor (Ajustes → Sistema). Reactivos: cualquier
// vista los lee tras loadSettings(); el toggle PGS cambia el comportamiento
// de selección de subtítulos en toda la app.
export const gsettings = ref({ pgsSubs: false })

export async function loadSettings() {
  try { gsettings.value = await api.get('/api/settings') } catch { /* defaults */ }
  return gsettings.value
}

export async function saveSettings(patch) {
  gsettings.value = await api.put('/api/settings', patch)
  return gsettings.value
}
