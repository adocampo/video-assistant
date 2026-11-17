<script setup>
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'

const { t } = useI18n()

const me = ref(null)
const form = ref({ display_name: '', avatar_url: '' })
const pwd = ref({ password: '', confirm: '' })
const sessions = ref([])
const tokens = ref([])

const avatarDialog = ref(false)
const avatarUrl = ref('')
const tokenDialog = ref(false)
const tokenName = ref('')
const newToken = ref('')
const snackbar = ref({ show: false, text: '' })
const error = ref('')

onMounted(async () => {
  me.value = await api.get('/api/auth/me').catch(() => null)
  if (me.value) {
    form.value.display_name = me.value.display_name || ''
    form.value.avatar_url = me.value.avatar_url || ''
  }
  sessions.value = await api.get('/api/auth/sessions').catch(() => [])
  tokens.value = await api.get('/api/auth/tokens').catch(() => [])
})

function notify(text) {
  snackbar.value = { show: true, text }
}

function fmt(iso) {
  return new Date(iso).toLocaleString(undefined, {
    day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  })
}

async function saveProfile() {
  error.value = ''
  try {
    me.value = await api.post('/api/auth/profile', form.value)
    notify(t('profile.saved'))
  } catch (e) {
    error.value = e.message
  }
}

async function saveAvatar() {
  await api.post('/api/auth/profile', { avatar_url: avatarUrl.value })
  me.value = await api.get('/api/auth/me')
  form.value.avatar_url = me.value.avatar_url || ''
  avatarDialog.value = false
  notify(t('profile.saved'))
}

async function changePassword() {
  error.value = ''
  if (pwd.value.password !== pwd.value.confirm) {
    error.value = t('profile.password.mismatch')
    return
  }
  await api.post('/api/auth/password', { password: pwd.value.password })
  pwd.value = { password: '', confirm: '' }
  notify(t('profile.password.updated'))
}

async function createToken() {
  const res = await api.post('/api/auth/tokens', { name: tokenName.value })
  tokens.value = await api.get('/api/auth/tokens')
  tokenDialog.value = false
  newToken.value = res.token
  tokenName.value = ''
}

async function deleteToken(id) {
  await api.delete(`/api/auth/tokens/${id}`)
  tokens.value = await api.get('/api/auth/tokens')
}

async function copyToken() {
  await navigator.clipboard.writeText(newToken.value)
}

const roleLabel = computed(() =>
  me.value?.role === 'admin' ? t('profile.roleAdmin') : t('profile.roleUser'))
</script>

<template>
  <div class="mx-auto" style="max-width: 900px">
    <v-snackbar v-model="snackbar.show" timeout="2500" color="primary"
                location="bottom right">
      {{ snackbar.text }}
    </v-snackbar>

    <!-- Configuración de la cuenta -->
    <v-card class="va-card mb-6" variant="flat">
      <v-card-title class="va-card-title">{{ t('profile.account.title') }}</v-card-title>
      <v-card-subtitle class="va-card-desc">{{ t('profile.account.desc') }}</v-card-subtitle>
      <v-card-text class="d-flex gap-6 pt-2">
        <div class="d-flex flex-column align-center" style="flex: none">
          <div style="position: relative">
            <v-avatar :size="96" color="primary"
                      :image="me?.avatar_url || undefined">
              <v-icon v-if="!me?.avatar_url" size="48">mdi-account</v-icon>
            </v-avatar>
            <v-btn icon="mdi-camera" size="small" variant="flat"
                   color="grey-darken-2" style="position: absolute; right: -4px; bottom: -4px"
                   @click="avatarUrl = form.avatar_url; avatarDialog = true" />
          </div>
        </div>
        <div class="flex-grow-1" style="max-width: 560px">
          <v-text-field v-model="me.username" :label="t('profile.username')"
                        readonly variant="outlined" density="comfortable"
                        bg-color="grey-darken-4" class="mb-4" />
          <div class="mb-1">{{ t('profile.displayName') }}</div>
          <v-text-field v-model="form.display_name" variant="outlined"
                        density="comfortable" bg-color="grey-darken-4"
                        hide-details="auto" />
          <div class="text-caption text-medium-emphasis my-1">
            {{ t('profile.optional') }}
          </div>
          <div class="mb-1">{{ t('profile.role') }}</div>
          <v-text-field :model-value="roleLabel" readonly variant="outlined"
                        density="comfortable" bg-color="grey-darken-4"
                        hide-details="auto" />
          <v-btn color="primary" class="mt-5" @click="saveProfile">
            {{ t('profile.save') }}
          </v-btn>
        </div>
      </v-card-text>
    </v-card>

    <!-- Cambiar contraseña -->
    <v-card v-if="me?.local" class="va-card mb-6" variant="flat">
      <v-card-title class="va-card-title">{{ t('profile.password.title') }}</v-card-title>
      <v-card-subtitle class="va-card-desc">{{ t('profile.password.desc') }}</v-card-subtitle>
      <v-card-text class="pt-2" style="max-width: 560px">
        <div class="mb-1">{{ t('profile.password.new') }}</div>
        <v-text-field v-model="pwd.password" type="password" variant="outlined"
                      density="comfortable" bg-color="grey-darken-4"
                      hide-details="auto" />
        <div class="mb-1 mt-4">{{ t('profile.password.confirm') }}</div>
        <v-text-field v-model="pwd.confirm" type="password" variant="outlined"
                      density="comfortable" bg-color="grey-darken-4"
                      hide-details="auto" />
        <v-alert v-if="error" type="error" density="compact" variant="tonal"
                 class="mt-4">
          {{ error }}
        </v-alert>
        <v-btn color="primary" class="mt-5"
               :disabled="pwd.password.length < 4"
               @click="changePassword">
          {{ t('profile.password.update') }}
        </v-btn>
      </v-card-text>
    </v-card>

    <!-- Sesiones activas -->
    <v-card class="va-card mb-6" variant="flat">
      <v-card-title class="va-card-title">{{ t('profile.sessions.title') }}</v-card-title>
      <v-card-subtitle class="va-card-desc">{{ t('profile.sessions.desc') }}</v-card-subtitle>
      <v-card-text class="pt-2">
        <div v-for="(s, i) in sessions" :key="i" class="va-row">
          <v-icon class="mr-4" color="grey-lighten-1" size="26">mdi-monitor</v-icon>
          <div class="flex-grow-1" style="min-width: 0">
            <div class="font-weight-medium">
              {{ s.client }}
              <v-chip v-if="s.current" size="x-small" variant="tonal"
                      color="primary" class="ml-2">
                {{ t('profile.sessions.current') }}
              </v-chip>
            </div>
            <div class="text-caption text-medium-emphasis">
              {{ t('profile.sessions.created') }}: {{ fmt(s.created_at) }}
              · {{ t('profile.sessions.expires') }}: {{ fmt(s.expires_at) }}
            </div>
          </div>
        </div>
      </v-card-text>
    </v-card>

    <!-- Tokens de API -->
    <v-card class="va-card" variant="flat">
      <div class="d-flex align-center pa-4 pb-0">
        <div class="flex-grow-1">
          <div class="va-card-title">{{ t('profile.tokens.title') }}</div>
          <div class="va-card-desc">{{ t('profile.tokens.desc') }}</div>
        </div>
        <v-btn color="primary" variant="flat" prepend-icon="mdi-plus"
               @click="tokenDialog = true">
          {{ t('profile.tokens.create') }}
        </v-btn>
      </div>
      <v-card-text>
        <v-alert v-if="newToken" type="info" variant="tonal" class="mb-4"
                 closable>
          <div class="mb-1">{{ t('profile.tokens.createdMsg') }}</div>
          <div class="d-flex align-center gap-2">
            <code style="word-break: break-all">{{ newToken }}</code>
            <v-btn icon="mdi-content-copy" size="x-small" variant="text"
                   @click="copyToken" />
          </div>
        </v-alert>
        <div v-for="tk in tokens" :key="tk.id" class="va-row">
          <v-icon class="mr-4" color="grey-lighten-1" size="26">mdi-key-variant</v-icon>
          <div class="flex-grow-1" style="min-width: 0">
            <div class="font-weight-medium">{{ tk.name }}</div>
            <div class="text-caption text-medium-emphasis">
              {{ t('profile.tokens.created') }}: {{ fmt(tk.created_at) }}
              · {{ t('profile.tokens.lastUsed') }}:
              {{ tk.last_used_at ? fmt(tk.last_used_at) : t('profile.tokens.never') }}
            </div>
          </div>
          <v-btn icon="mdi-delete-outline" variant="text" size="small"
                 :title="t('profile.tokens.revoke')" color="error"
                 @click="deleteToken(tk.id)" />
        </div>
      </v-card-text>
    </v-card>

    <!-- Diálogo: avatar por URL -->
    <v-dialog v-model="avatarDialog" max-width="420">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <v-card-title class="text-h6 text-center">{{ t('profile.avatar.title') }}</v-card-title>
        <v-card-subtitle class="text-center">{{ t('profile.avatar.desc') }}</v-card-subtitle>
        <v-card-text class="d-flex flex-column align-center">
          <v-avatar :size="120" color="primary" class="mb-4"
                    :image="avatarUrl || me?.avatar_url || undefined">
            <v-icon v-if="!(avatarUrl || me?.avatar_url)" size="56">mdi-account</v-icon>
          </v-avatar>
          <div class="w-100 mb-1">{{ t('profile.avatar.url') }}</div>
          <v-text-field v-model="avatarUrl" variant="outlined"
                        density="comfortable" autofocus />
          <div class="text-caption text-medium-emphasis w-100">
            {{ t('profile.avatar.hint') }}
          </div>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="avatarDialog = false">
            {{ t('profile.avatar.cancel') }}
          </v-btn>
          <v-btn color="primary" variant="flat" @click="saveAvatar">
            {{ t('profile.avatar.save') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Diálogo: crear token -->
    <v-dialog v-model="tokenDialog" max-width="420">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <v-card-title class="text-h6">{{ t('profile.tokens.create') }}</v-card-title>
        <v-card-text>
          <v-text-field v-model="tokenName" :label="t('profile.tokens.name')"
                        variant="outlined" density="comfortable" autofocus
                        @keyup.enter="tokenName && createToken()" />
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="tokenDialog = false">
            {{ t('profile.avatar.cancel') }}
          </v-btn>
          <v-btn color="primary" variant="flat" :disabled="!tokenName"
                 @click="createToken">
            {{ t('profile.tokens.create') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
/* Cards estilo MA: #232323 sobre #181818, radius 12 */
.va-card {
  background: #232323 !important;
  border-radius: 12px !important;
}
.va-card-title {
  font-size: 1.05rem;
  font-weight: 600;
  padding-bottom: 0;
}
.va-card-desc {
  font-size: 0.85rem;
  color: #a0a0a0;
  padding-bottom: 8px;
}
.va-row {
  display: flex;
  align-items: center;
  background: #1b1b1b;
  border: 1px solid #3d3d3d;
  border-radius: 10px;
  padding: 14px 16px;
  margin-bottom: 10px;
}
</style>
