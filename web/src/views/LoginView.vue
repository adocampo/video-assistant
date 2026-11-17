<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import VaLogo from '../components/VaLogo.vue'

const { t } = useI18n()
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
  <v-main class="d-flex align-center justify-center"
          style="min-height: 100vh; background: #181818">
    <v-container style="max-width: 520px">
      <div class="text-center mb-6">
        <VaLogo :size="64" class="mx-auto" />
        <h1 class="text-h5 mt-3">{{ t('app.name') }}</h1>
        <div class="text-caption text-medium-emphasis">
          {{ t('app.tagline') }}
        </div>
      </div>
      <v-card elevation="8" rounded="lg">
        <v-card-text class="pa-8">
          <v-tabs v-model="tab" block density="comfortable">
            <v-tab value="local">{{ t('login.local') }}</v-tab>
            <v-tab v-if="status.ha_login" value="ha">{{ t('login.ha') }}</v-tab>
          </v-tabs>

          <v-window v-model="tab" class="mt-6">
            <v-window-item value="local">
              <v-form @submit.prevent="submitLocal">
                <div class="lf-label">{{ t('login.username') }}</div>
                <v-text-field v-model="local.username" autocomplete="username"
                              variant="outlined" density="comfortable"
                              hide-details="auto" autofocus class="mb-4" />
                <div class="lf-label">{{ t('login.password') }}</div>
                <v-text-field v-model="local.password"
                              type="password" autocomplete="current-password"
                              variant="outlined" density="comfortable"
                              hide-details="auto" />
                <v-btn type="submit" color="primary" block :loading="busy"
                       :disabled="!local.username || !local.password"
                       class="mt-6">
                  {{ t('login.signIn') }}
                </v-btn>
              </v-form>
            </v-window-item>

            <v-window-item v-if="status.ha_login" value="ha">
              <v-form @submit.prevent="submitHa">
                <div class="text-body-2 text-medium-emphasis mb-3">
                  {{ t('login.haHelp', { url: status.ha_url }) }}
                </div>
                <div class="lf-label">Token (eyJab...)</div>
                <v-text-field v-model="pat" type="password" variant="outlined"
                              density="comfortable" hide-details="auto"
                              autofocus />
                <v-btn type="submit" color="primary" block :loading="busy"
                       :disabled="pat.length < 10" class="mt-6">
                  {{ t('login.signInHa') }}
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

<style scoped>
.lf-label {
  font-size: 14px;
  margin-bottom: 6px;
}
</style>
