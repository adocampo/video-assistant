<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import VassLogo from '../components/VassLogo.vue'

const { t } = useI18n()
const router = useRouter()
const status = ref({ ha_login: false })
const busy = ref(false)
const error = ref('')
const local = ref({ username: '', password: '' })
const showPwd = ref(false)

// OAuth2 con HA llegará en F4; de momento el botón abre el diálogo
// de token (PAT) que ya funciona
const haDialog = ref(false)
const pat = ref('')
const haBusy = ref(false)
const haError = ref('')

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
  haBusy.value = true
  haError.value = ''
  try {
    await api.post('/api/auth/login/ha', { pat: pat.value })
    router.push('/')
  } catch (e) {
    haError.value = e.message
  } finally {
    haBusy.value = false
  }
}
</script>

<template>
  <v-main class="d-flex align-center justify-center"
          style="min-height: 100vh; background: rgb(var(--v-theme-background))">
    <v-container style="max-width: 880px" class="py-10">
      <v-card rounded="xl" class="pa-6 pa-sm-12" style="background: rgb(var(--v-theme-surface))">
        <div class="text-center mb-8">
          <VassLogo :size="72" class="mx-auto" />
          <h1 class="text-h4 font-weight-bold mt-4">{{ t('app.name') }}</h1>
          <div class="text-body-2 text-medium-emphasis mt-1">
            {{ t('app.tagline') }}
          </div>
        </div>

        <v-form @submit.prevent="submitLocal">
          <div class="lf-label">{{ t('login.username') }}</div>
          <v-text-field v-model="local.username" autocomplete="username"
                        variant="outlined" density="comfortable"
                        hide-details="auto" autofocus class="mb-5" />
          <div class="lf-label">{{ t('login.password') }}</div>
          <v-text-field v-model="local.password"
                        :type="showPwd ? 'text' : 'password'"
                        autocomplete="current-password" variant="outlined"
                        density="comfortable" hide-details="auto"
                        :append-icon="showPwd ? 'mdi-eye-off' : 'mdi-eye'"
                        @click:append="showPwd = !showPwd" />
          <v-btn type="submit" color="primary" block size="large"
                 :loading="busy" :disabled="!local.username || !local.password"
                 class="mt-8">
            {{ t('login.signIn') }}
          </v-btn>
        </v-form>

        <v-btn v-if="status.ha_login" block size="large" variant="outlined"
               class="mt-4 ha-btn" @click="haDialog = true">
          <template #prepend>
            <v-icon color="#03a9f4" class="mr-2">mdi-home-automation</v-icon>
          </template>
          {{ t('login.signInHa') }}
        </v-btn>

        <v-alert v-if="error" type="error" density="compact" variant="tonal"
                 class="mt-4">
          {{ error }}
        </v-alert>
      </v-card>
    </v-container>

    <!-- Diálogo HA: por ahora token PAT; en F4 será OAuth2 -->
    <v-dialog v-model="haDialog" max-width="480">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6 text-center">
          {{ t('login.signInHa') }}
        </v-card-title>
        <v-card-text>
          <div class="text-body-2 text-medium-emphasis mb-4">
            {{ t('login.haHelp', { url: status.ha_url }) }}
          </div>
          <div class="lf-label">Token (eyJab...)</div>
          <v-text-field v-model="pat" type="password" variant="outlined"
                        density="comfortable" hide-details="auto" autofocus
                        @keyup.enter="pat.length >= 10 && submitHa()" />
          <v-alert v-if="haError" type="error" density="compact"
                   variant="tonal" class="mt-4">
            {{ haError }}
          </v-alert>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="haDialog = false">
            {{ t('common.cancel') }}
          </v-btn>
          <v-btn color="primary" :loading="haBusy" :disabled="pat.length < 10"
                 @click="submitHa">
            {{ t('login.signIn') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </v-main>
</template>

<style scoped>
.lf-label {
  font-size: 14px;
  margin-bottom: 6px;
}
.ha-btn {
  border-color: rgba(var(--v-theme-on-surface), 0.15) !important;
  color: #fff !important;
}
</style>
