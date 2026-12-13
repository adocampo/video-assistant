<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import VassLogo from '../components/VassLogo.vue'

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
    // setup closed while we were here (another admin was created): go to login
    if (e.status === 403) { router.replace('/login'); return }
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <v-main class="d-flex align-center justify-center"
          style="min-height: 100vh; background: rgb(var(--v-theme-background))">
    <v-container style="max-width: 440px">
      <div class="text-center mb-6">
        <VassLogo :size="64" class="mx-auto" />
        <h1 class="text-h5 mt-3">{{ t('setup.title') }}</h1>
        <div class="text-caption text-medium-emphasis">
          {{ t('setup.subtitle') }}
        </div>
      </div>
      <v-card elevation="8" rounded="lg">
        <v-card-text class="pa-8">
          <v-form @submit.prevent="submit">
            <div class="lf-label">{{ t('login.username') }}</div>
            <v-text-field v-model="form.username" variant="outlined"
                          density="comfortable" hide-details="auto"
                          autofocus class="mb-4" />
            <div class="lf-label">{{ t('login.password') }}</div>
            <v-text-field v-model="form.password" type="password"
                          variant="outlined" density="comfortable"
                          hide-details="auto" />
            <v-btn type="submit" color="primary" block :loading="busy"
                   :disabled="!form.username || form.password.length < 4"
                   class="mt-6">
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

<style scoped>
.lf-label {
  font-size: 14px;
  margin-bottom: 6px;
}
</style>
