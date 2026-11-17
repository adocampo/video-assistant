<script setup>
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'
import UserAvatar from '../components/UserAvatar.vue'

const { t } = useI18n()
const router = useRouter()

const me = ref(null)
const form = ref({ display_name: '', avatar_url: '' })
const pwd = ref({ password: '', confirm: '' })
const sessions = ref([])
const tokens = ref([])

const avatarDialog = ref(false)
const avatarUrl = ref('')
const avatarBroken = ref(false)
const tokenDialog = ref(false)
const tokenName = ref('')
const tokenShown = ref(null) // { name, token } recién creado
const revokeDialog = ref(null) // token pendiente de confirmación de borrado
const snackbar = ref({ show: false, text: '' })
const error = ref('')
const pwdError = ref('')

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

function announceMe() {
  window.dispatchEvent(new Event('va:me'))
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
    announceMe()
    notify(t('profile.saved'))
  } catch (e) {
    error.value = e.message
  }
}

function openAvatarDialog() {
  avatarUrl.value = form.value.avatar_url || ''
  avatarBroken.value = false
  error.value = ''
  avatarDialog.value = true
}

async function saveAvatar() {
  error.value = ''
  try {
    me.value = await api.post('/api/auth/profile', { avatar_url: avatarUrl.value })
    form.value.avatar_url = me.value.avatar_url || ''
    avatarDialog.value = false
    announceMe()
    notify(t('profile.saved'))
  } catch (e) {
    error.value = e.message
  }
}

async function changePassword() {
  pwdError.value = ''
  if (pwd.value.password !== pwd.value.confirm) {
    pwdError.value = t('profile.password.mismatch')
    return
  }
  await api.post('/api/auth/password', { password: pwd.value.password })
  pwd.value = { password: '', confirm: '' }
  notify(t('profile.password.updated'))
}

async function deleteSession(s) {
  await api.delete(`/api/auth/sessions/${s.token}`)
  if (s.current) {
    router.push('/login')
    return
  }
  sessions.value = await api.get('/api/auth/sessions')
}

async function createToken() {
  const res = await api.post('/api/auth/tokens', { name: tokenName.value })
  tokens.value = await api.get('/api/auth/tokens')
  tokenDialog.value = false
  tokenName.value = ''
  tokenShown.value = { name: res.name, token: res.token }
  notify(t('profile.tokens.createdToast'))
}

async function deleteToken(id) {
  await api.delete(`/api/auth/tokens/${id}`)
  tokens.value = await api.get('/api/auth/tokens')
}

function confirmRevoke() {
  if (!revokeDialog.value) return
  const tk = revokeDialog.value
  revokeDialog.value = null
  deleteToken(tk.id).then(() => notify(t('profile.tokens.revokedToast')))
}

async function copyToken(token) {
  await navigator.clipboard.writeText(token)
}

const roleLabel = computed(() =>
  me.value?.role === 'admin' ? t('profile.roleAdmin') : t('profile.roleUser'))

// Los botones solo se encienden si su formulario tiene cambios
const accountDirty = computed(() => !!me.value && (
  form.value.display_name !== (me.value.display_name || '') ||
  form.value.avatar_url !== (me.value.avatar_url || '')
))
const pwdReady = computed(() =>
  pwd.value.password.length >= 4 && pwd.value.password === pwd.value.confirm)
const avatarDirty = computed(() => !!me.value &&
  avatarUrl.value !== (me.value.avatar_url || ''))
</script>

<template>
  <div>
    <v-snackbar v-model="snackbar.show" timeout="3000" location="bottom right"
                class="va-toast">
      <div class="d-flex align-center" style="gap: 8px">
        <v-icon size="18">mdi-check-circle-outline</v-icon>
        <span>{{ snackbar.text }}</span>
      </div>
      <div class="toast-progress"></div>
    </v-snackbar>

    <!-- Configuración de la cuenta -->
    <v-card class="va-card mb-6" variant="flat">
      <v-card-title class="va-card-title">{{ t('profile.account.title') }}</v-card-title>
      <v-card-subtitle class="va-card-desc">{{ t('profile.account.desc') }}</v-card-subtitle>
      <v-card-text class="d-flex account-body">
        <div class="avatar-col">
          <div style="position: relative">
            <UserAvatar :user="me" :size="96" circle />
            <button class="cam-btn" :title="t('profile.avatar.title')"
                    @click="openAvatarDialog">
              <v-icon size="15">mdi-camera</v-icon>
            </button>
          </div>
        </div>
        <div class="flex-grow-1 fields-col" style="min-width: 0">
          <div class="field-label">{{ t('profile.username') }}</div>
          <v-text-field :model-value="me?.username" readonly variant="outlined"
                        density="comfortable" bg-color="grey-darken-4"
                        hide-details="auto" class="mb-4" />
          <div class="field-label">{{ t('profile.displayName') }}</div>
          <v-text-field v-model="form.display_name" variant="outlined"
                        density="comfortable" bg-color="grey-darken-4"
                        hide-details="auto" />
          <div class="field-hint">{{ t('profile.optional') }}</div>
          <div class="field-label">{{ t('profile.role') }}</div>
          <v-text-field :model-value="roleLabel" readonly variant="outlined"
                        density="comfortable" bg-color="grey-darken-4"
                        hide-details="auto" />
          <v-alert v-if="error" type="error" density="compact" variant="tonal"
                   class="mt-4">
            {{ error }}
          </v-alert>
          <v-btn color="primary" class="mt-5" :disabled="!accountDirty"
                 @click="saveProfile">
            {{ t('profile.save') }}
          </v-btn>
        </div>
      </v-card-text>
    </v-card>

    <!-- Cambiar contraseña -->
    <v-card v-if="me?.local" class="va-card mb-6" variant="flat">
      <v-card-title class="va-card-title">{{ t('profile.password.title') }}</v-card-title>
      <v-card-subtitle class="va-card-desc">{{ t('profile.password.desc') }}</v-card-subtitle>
      <v-card-text class="pt-2">
        <div class="field-label">{{ t('profile.password.new') }}</div>
        <v-text-field v-model="pwd.password" type="password" variant="outlined"
                      density="comfortable" bg-color="grey-darken-4"
                      hide-details="auto" />
        <div class="field-label mt-4">{{ t('profile.password.confirm') }}</div>
        <v-text-field v-model="pwd.confirm" type="password" variant="outlined"
                      density="comfortable" bg-color="grey-darken-4"
                      hide-details="auto" />
        <v-alert v-if="pwdError" type="error" density="compact" variant="tonal"
                 class="mt-4">
          {{ pwdError }}
        </v-alert>
        <v-btn color="primary" class="mt-5"
               :disabled="!pwdReady"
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
          <v-btn icon="mdi-delete-outline" variant="text" size="small"
                 :title="t('profile.sessions.revoke')" color="error"
                 @click="deleteSession(s)" />
        </div>
      </v-card-text>
    </v-card>

    <!-- Tokens de API -->
    <v-card class="va-card" variant="flat">
      <div class="d-flex align-center tokens-head">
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
                 @click="revokeDialog = tk" />
        </div>
      </v-card-text>
    </v-card>

    <!-- Diálogo: avatar por URL -->
    <v-dialog v-model="avatarDialog" max-width="420">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <v-card-title class="text-h6 text-center">{{ t('profile.avatar.title') }}</v-card-title>
        <v-card-subtitle class="text-center">{{ t('profile.avatar.desc') }}</v-card-subtitle>
        <v-card-text class="d-flex flex-column align-center">
          <div class="avatar-preview mb-4">
            <img v-if="avatarUrl && !avatarBroken" :src="avatarUrl"
                 style="width: 100%; height: 100%; object-fit: cover"
                 @error="avatarBroken = true" @load="avatarBroken = false">
            <v-icon v-else size="56">mdi-account</v-icon>
          </div>
          <div class="field-label w-100">{{ t('profile.avatar.url') }}</div>
          <v-text-field v-model="avatarUrl" variant="outlined"
                        density="comfortable" autofocus
                        hide-details="auto" class="w-100"
                        @keyup.enter="saveAvatar" />
          <div class="text-caption text-medium-emphasis w-100 mt-1">
            {{ avatarBroken ? t('profile.avatar.broken') : t('profile.avatar.hint') }}
          </div>
          <v-alert v-if="error" type="error" density="compact" variant="tonal"
                   class="mt-3 w-100">
            {{ error }}
          </v-alert>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="avatarDialog = false">
            {{ t('profile.avatar.cancel') }}
          </v-btn>
          <v-btn color="primary" variant="flat" :disabled="!avatarDirty"
                 @click="saveAvatar">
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
          <div class="field-label">{{ t('profile.tokens.name') }}</div>
          <v-text-field v-model="tokenName" variant="outlined" density="comfortable"
                        autofocus hide-details="auto"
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

    <!-- Diálogo: token recién creado (se muestra una sola vez) -->
    <v-dialog :model-value="!!tokenShown" max-width="520"
              @update:model-value="v => { if (!v) tokenShown = null }">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <div class="d-flex align-center">
          <v-card-title class="flex-grow-1 text-center text-h6">
            {{ tokenShown?.name }}
          </v-card-title>
          <v-btn icon="mdi-close" variant="text" size="small"
                 @click="tokenShown = null" />
        </div>
        <v-card-text>
          <div class="mb-3">{{ t('profile.tokens.createdMsg') }}</div>
          <div class="token-box d-flex align-center" style="gap: 10px">
            <code class="flex-grow-1"
                  style="word-break: break-all">{{ tokenShown?.token }}</code>
            <v-btn icon="mdi-content-copy" variant="text" size="small"
                   @click="copyToken(tokenShown?.token)" />
          </div>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn color="primary" variant="flat"
                 @click="tokenShown = null">
            {{ t('profile.tokens.close') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- Diálogo: confirmar revocación de token -->
    <v-dialog :model-value="!!revokeDialog" max-width="480"
              @update:model-value="v => { if (!v) revokeDialog = null }">
      <v-card variant="flat" color="grey-darken-4" class="pa-2">
        <div class="d-flex align-center">
          <v-card-title class="flex-grow-1 text-center text-h6">
            {{ t('profile.tokens.revokeTitle') }}
          </v-card-title>
          <v-btn icon="mdi-close" variant="text" size="small"
                 @click="revokeDialog = null" />
        </div>
        <v-card-text>
          <div class="mb-3">{{ t('profile.tokens.revokeConfirm') }}</div>
          <div class="revoke-box">{{ revokeDialog?.name }}</div>
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="revokeDialog = null">
            {{ t('profile.avatar.cancel') }}
          </v-btn>
          <v-btn color="error" variant="flat" @click="confirmRevoke">
            {{ t('profile.tokens.revokeBtn') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
/* Cards estilo MA: #232323 sobre #181818, radius 12, padding simétrico */
.va-card {
  background: #232323 !important;
  border-radius: 12px !important;
}
.va-card :deep(.v-card-title) {
  font-size: 1.05rem;
  font-weight: 600;
  padding: 16px 24px 0;
}
.va-card :deep(.v-card-subtitle) {
  font-size: 0.85rem;
  color: #a0a0a0;
  padding: 0 24px 8px;
}
.va-card :deep(.v-card-text) {
  padding: 12px 24px 24px;
}
.tokens-head {
  padding: 16px 24px 0;
}

/* avatar separado de los campos */
.account-body { gap: 32px; }
.avatar-col { flex: none; }

/* labels consistentes por encima de cada campo */
.field-label {
  font-size: 14px;
  margin-bottom: 6px;
}
.field-hint {
  font-size: 12px;
  color: #a0a0a0;
  margin: 4px 0 14px;
}

/* botón de cámara: círculo transparente sobre el avatar */
.cam-btn {
  position: absolute;
  right: -2px;
  bottom: -2px;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  border: 1.5px solid rgba(255, 255, 255, 0.75);
  background: rgba(0, 0, 0, 0.35);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  padding: 0;
}
.cam-btn:hover { background: rgba(0, 0, 0, 0.6); }

/* previsualización del avatar en el diálogo */
.avatar-preview {
  width: 120px;
  height: 120px;
  border-radius: 50%;
  overflow: hidden;
  background: rgb(var(--v-theme-primary));
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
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

/* caja del token recién creado */
.token-box {
  background: #1b1b1b;
  border: 1px solid #3d3d3d;
  border-radius: 8px;
  padding: 10px 14px;
}

/* caja rojiza del token a revocar en la confirmación */
.revoke-box {
  background: rgba(244, 67, 54, 0.16);
  border-radius: 8px;
  padding: 14px 16px;
  font-weight: 600;
}
</style>
