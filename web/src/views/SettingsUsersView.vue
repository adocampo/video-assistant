<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'

const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.users.title') }]
const users = ref(null)
const denied = ref(false)
const snackbar = ref({ show: false, text: '', error: false })
function toast(text, error = false) {
  snackbar.value = { show: true, text, error }
}

async function load() {
  try { users.value = await api.get('/api/users') }
  catch (e) { if (e.status === 403) denied.value = true }
}
onMounted(load)

const fmtDate = (iso) => new Date(iso).toLocaleDateString(undefined,
  { day: '2-digit', month: 'short', year: 'numeric' })
const initials = (name) => (name || '?').slice(0, 2).toUpperCase()

// --- create / edit ---
const dialog = ref(false)
const editing = ref(null)              // null = create
const form = ref({ username: '', password: '', role: 'user' })
const busy = ref(false)
const showPass = ref(false)
function openAdd() {
  editing.value = null
  form.value = { username: '', password: '', role: 'user' }
  dialog.value = true
}
function openEdit(u) {
  editing.value = u
  form.value = { username: u.username, password: '', role: u.role }
  dialog.value = true
}
async function save() {
  busy.value = true
  try {
    if (editing.value) {
      const body = { role: form.value.role }
      if (form.value.password) body.password = form.value.password
      await api.put(`/api/users/${editing.value.id}`, body)
    } else {
      await api.post('/api/users', form.value)
    }
    dialog.value = false
    toast(t('users.saved'))
    await load()
  } catch (e) { toast(e.message || String(e), true) }
  finally { busy.value = false }
}

// --- delete (with confirmation) ---
const confirmDel = ref(false)
const delTarget = ref(null)
function askDel(u) { delTarget.value = u; confirmDel.value = true }
async function delUser() {
  try {
    await api.delete(`/api/users/${delTarget.value.id}`)
    confirmDel.value = false
    delTarget.value = null
    toast(t('users.deleted'))
    await load()
  } catch (e) {
    confirmDel.value = false
    toast(e.message || String(e), true)
  }
}
</script>

<template>
  <div class="w-100 mx-auto" style="max-width: 900px">
    <v-snackbar v-model="snackbar.show" timeout="3500" location="bottom right"
                :color="snackbar.error ? 'error' : undefined"
                :timer="snackbar.error ? undefined : '#1e7d37'">
      <div class="d-flex align-center" style="gap: 8px">
        <v-icon size="18">
          {{ snackbar.error ? 'mdi-alert-circle-outline' : 'mdi-check-circle-outline' }}
        </v-icon>
        <span>{{ snackbar.text }}</span>
      </div>
    </v-snackbar>

    <v-alert v-if="denied" type="warning" variant="tonal">
      {{ t('users.notAllowed') }}
    </v-alert>

    <SectionCard v-else icon="mdi-account-group" color="#00acc1"
                 :title="t('users.title')" :desc="t('users.desc')">
      <template #actions>
        <v-btn color="primary" variant="flat" size="small"
               prepend-icon="mdi-account-plus-outline" @click="openAdd">
          {{ t('users.create') }}
        </v-btn>
      </template>

      <div v-if="users && !users.length" class="text-body-2 text-medium-emphasis">
        {{ t('users.none') }}
      </div>
      <div v-for="u in users" :key="u.id" class="user-row">
        <v-avatar :color="u.role === 'admin' ? '#e5a00d' : '#2979ff'" size="36"
                  class="text-caption font-weight-bold"
                  :style="{ color: '#101010' }">
          {{ initials(u.username) }}
        </v-avatar>
        <div style="min-width: 0; flex: 1">
          <div class="d-flex align-center flex-wrap" style="gap: 8px">
            <span class="text-truncate">{{ u.username }}</span>
            <v-chip size="x-small" variant="tonal"
                    :color="u.role === 'admin' ? 'warning' : 'primary'">
              {{ u.role === 'admin' ? t('users.admin') : t('users.user') }}
            </v-chip>
            <v-chip size="x-small" variant="outlined">
              <v-icon start size="13">
                {{ u.local ? 'mdi-lock-outline' : 'mdi-home-automation' }}
              </v-icon>
              {{ u.local ? t('users.localUser') : t('users.haUser') }}
            </v-chip>
          </div>
          <div class="text-caption text-medium-emphasis text-truncate">
            <template v-if="u.ha_name">{{ u.ha_name }} · </template>
            {{ t('users.created') }} {{ fmtDate(u.created_at) }}
          </div>
        </div>
        <v-btn icon variant="text" size="small" :title="t('users.edit')"
               @click="openEdit(u)">
          <v-icon size="18">mdi-pencil-outline</v-icon>
        </v-btn>
        <v-btn icon variant="text" size="small" :title="t('common.delete')"
               @click="askDel(u)">
          <v-icon size="18">mdi-delete-outline</v-icon>
        </v-btn>
      </div>
    </SectionCard>

    <!-- create / edit -->
    <v-dialog v-model="dialog" max-width="440">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">
          {{ editing ? `${t('users.edit')} · ${editing.username}` : t('users.create') }}
        </v-card-title>
        <v-card-text>
          <v-text-field v-if="!editing" v-model="form.username"
                        :label="t('users.username')" variant="outlined"
                        density="compact" autocomplete="off" class="mb-2" />
          <v-select v-model="form.role" :label="t('users.role')" variant="outlined"
                    density="compact" class="mb-2"
                    :items="[{ title: t('users.user'), value: 'user' },
                             { title: t('users.admin'), value: 'admin' }]" />
          <v-text-field v-model="form.password" variant="outlined" density="compact"
                        :label="editing ? t('users.newPassword') : t('users.password')"
                        :hint="editing ? t('users.newPasswordHint') : t('users.passwordHint')"
                        persistent-hint autocomplete="new-password"
                        :type="showPass ? 'text' : 'password'"
                        :append-icon="showPass ? 'mdi-eye-off' : 'mdi-eye'"
                        @click:append="showPass = !showPass" />
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="dialog = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" variant="flat" :loading="busy"
                 :disabled="!editing && (!form.username || !form.password)"
                 @click="save">
            {{ t('common.save') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- delete confirmation -->
    <v-dialog v-model="confirmDel" max-width="380">
      <v-card variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ t('users.deleteTitle') }}</v-card-title>
        <v-card-text class="text-body-2">
          {{ t('users.deleteConfirm', { name: delTarget?.username || '' }) }}
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="confirmDel = false">{{ t('common.cancel') }}</v-btn>
          <v-btn color="error" @click="delUser">{{ t('common.delete') }}</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.user-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px;
  border-radius: 8px;
}
.user-row:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
</style>
