<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'

const router = useRouter()
const form = ref({ username: 'admin', password: '' })
const busy = ref(false)
const error = ref('')

async function submit() {
  busy.value = true
  error.value = ''
  try {
    await api.post('/api/auth/setup', form.value)
    router.push('/')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <v-main class="d-flex align-center justify-content-center"
          style="min-height: 100vh; background: rgb(18, 18, 24)">
    <v-container style="max-width: 440px">
      <div class="text-center mb-6">
        <v-icon size="56" color="primary">mdi-filmstrip-box-multiple</v-icon>
        <h1 class="text-h5 mt-2">Primer arranque</h1>
        <div class="text-caption text-medium-emphasis">
          Crea el usuario administrador de Video Assistant
        </div>
      </div>
      <v-card elevation="8" rounded="lg">
        <v-card-text class="pt-4">
          <v-form @submit.prevent="submit">
            <v-text-field v-model="form.username" label="Usuario"
                          variant="outlined" density="comfortable" autofocus />
            <v-text-field v-model="form.password" label="Contraseña"
                          type="password" variant="outlined"
                          density="comfortable" :rules="[v => v.length >= 4 || 'Mínimo 4 caracteres']" />
            <v-btn type="submit" color="primary" block :loading="busy"
                   :disabled="!form.username || form.password.length < 4">
              Crear administrador
            </v-btn>
          </v-form>
          <v-alert v-if="error" type="error" density="compact"
                   variant="tonal" class="mt-4">
            {{ error }}
          </v-alert>
        </v-card-text>
      </v-card>
    </v-container>
  </v-main>
</template>
