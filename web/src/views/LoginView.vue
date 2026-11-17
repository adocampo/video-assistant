<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'

const router = useRouter()
const tab = ref('local')
const status = ref({ ha_login: false })
const busy = ref(false)
const error = ref('')
const local = ref({ username: '', password: '' })
const pat = ref('')

api.get('/api/auth/status').then((s) => (status.value = s)).catch(() => {})

async function submitLocal() {
  busy.value = true
  error.value = ''
  try {
    await api.post('/api/auth/login', local.value)
    router.push('/')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function submitHa() {
  busy.value = true
  error.value = ''
  try {
    await api.post('/api/auth/login/ha', { pat: pat.value })
    router.push('/')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <v-main class="d-flex align-center justify-content-center fill-height"
          style="min-height: 100vh; background: rgb(18, 18, 24)">
    <v-container style="max-width: 440px">
      <div class="text-center mb-6">
        <v-icon size="56" color="primary">mdi-filmstrip-box-multiple</v-icon>
        <h1 class="text-h5 mt-2">Video Assistant</h1>
        <div class="text-caption text-medium-emphasis">
          vídeo para reproductores que no pueden con todo
        </div>
      </div>
      <v-card elevation="8" rounded="lg">
        <v-card-text class="pt-4">
          <v-tabs v-model="tab" block density="comfortable">
            <v-tab value="local">Local</v-tab>
            <v-tab v-if="status.ha_login" value="ha">Home Assistant</v-tab>
          </v-tabs>

          <v-window v-model="tab" class="mt-4">
            <v-window-item value="local">
              <v-form @submit.prevent="submitLocal">
                <v-text-field v-model="local.username" label="Usuario"
                              autocomplete="username" variant="outlined"
                              density="comfortable" autofocus />
                <v-text-field v-model="local.password" label="Contraseña"
                              type="password" autocomplete="current-password"
                              variant="outlined" density="comfortable" />
                <v-btn type="submit" color="primary" block :loading="busy"
                       :disabled="!local.username || !local.password">
                  Entrar
                </v-btn>
              </v-form>
            </v-window-item>

            <v-window-item v-if="status.ha_login" value="ha">
              <v-form @submit.prevent="submitHa">
                <div class="text-body-2 text-medium-emphasis mb-3">
                  Pega un <b>Personal Access Token</b> de Home Assistant
                  ({{ status.ha_url }}). Se valida contra HA y crea tu sesión.
                </div>
                <v-text-field v-model="pat" label="Token (eyJab...)"
                              type="password" variant="outlined"
                              density="comfortable" autofocus />
                <v-btn type="submit" color="primary" block :loading="busy"
                       :disabled="pat.length < 10">
                  Entrar con HA
                </v-btn>
              </v-form>
            </v-window-item>
          </v-window>

          <v-alert v-if="error" type="error" density="compact"
                   variant="tonal" class="mt-4">
            {{ error }}
          </v-alert>
        </v-card-text>
      </v-card>
    </v-container>
  </v-main>
</template>
