<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import VaLogo from '../components/VaLogo.vue'

const { t } = useI18n()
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
  <v-main class="d-flex align-center justify-center"
          style="min-height: 100vh; background: rgb(18, 18, 22)">
    <v-container style="max-width: 440px">
      <div class="text-center mb-6">
        <VaLogo :size="64" class="mx-auto" />
        <h1 class="text-h5 mt-3">{{ t('setup.title') }}</h1>
        <div class="text-caption text-medium-emphasis">
          {{ t('setup.subtitle') }}
        </div>
      </div>
      <v-card elevation="8" rounded="lg">
        <v-card-text class="pt-4">
          <v-form @submit.prevent="submit">
            <v-text-field v-model="form.username" :label="t('login.username')"
                          variant="outlined" density="comfortable" autofocus />
            <v-text-field v-model="form.password" :label="t('login.password')"
                          type="password" variant="outlined"
                          density="comfortable"
                          :rules="[v => v.length >= 4 || 'min 4']" />
            <v-btn type="submit" color="primary" block :loading="busy"
                   :disabled="!form.username || form.password.length < 4">
              {{ t('setup.create') }}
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
