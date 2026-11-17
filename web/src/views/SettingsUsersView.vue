<script setup>
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import DetailHeader from '../components/DetailHeader.vue'

const { t } = useI18n()
const users = ref(null)
const denied = ref(false)

onMounted(async () => {
  try {
    users.value = await api.get('/api/users')
  } catch (e) {
    if (e.status === 403) denied.value = true
  }
})
</script>

<template>
  <div>
    <DetailHeader icon="mdi-account-group" :title="t('settings.users.title')" />
    <v-alert v-if="denied" type="warning" variant="tonal">
      {{ t('users.notAllowed') }}
    </v-alert>
    <v-card v-else-if="users" variant="outlined">
      <v-table>
        <thead>
          <tr>
            <th>{{ t('users.username') }}</th>
            <th>{{ t('users.role') }}</th>
            <th>{{ t('users.local') }}</th>
            <th>{{ t('users.created') }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="u in users" :key="u.id">
            <td>
              {{ u.username }}
              <span v-if="u.ha_name" class="text-caption text-medium-emphasis">
                · {{ u.ha_name }}
              </span>
            </td>
            <td>{{ u.role === 'admin' ? t('users.admin') : t('users.user') }}</td>
            <td>{{ u.local ? t('users.yes') : t('users.no') }}</td>
            <td>{{ u.created_at.slice(0, 10) }}</td>
          </tr>
        </tbody>
      </v-table>
    </v-card>
  </div>
</template>
