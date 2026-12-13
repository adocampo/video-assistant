import { ref } from 'vue'
import { api } from './api'

// Global server settings (Settings → System). Reactive: any view reads them
// after loadSettings(); the PGS toggle changes subtitle selection behavior
// across the whole app.
export const gsettings = ref({ pgsSubs: false })

export async function loadSettings() {
  try { gsettings.value = await api.get('/api/settings') } catch { /* defaults */ }
  return gsettings.value
}

export async function saveSettings(patch) {
  gsettings.value = await api.put('/api/settings', patch)
  return gsettings.value
}
