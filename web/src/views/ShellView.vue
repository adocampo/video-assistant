<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'

const router = useRouter()
const me = ref(null)
const menu = ref(false)

onMounted(async () => {
  try {
    me.value = await api.get('/api/auth/me')
  } catch {
    router.push('/login')
  }
})

async function logout() {
  await api.post('/api/auth/logout').catch(() => {})
  router.push('/login')
}

const nav = [
  { to: '/', title: 'Estado', icon: 'mdi-monitor-dashboard' },
  { to: '/fuentes', title: 'Fuentes', icon: 'mdi-video-input-component' },
  { to: '/stream', title: 'Stream', icon: 'mdi-filmstrip' },
  { to: '/reproductores', title: 'Reproductores', icon: 'mdi-television-classic' },
]
</script>

<template>
  <v-main>
    <v-app-bar elevation="2" color="surface">
      <v-app-bar-title class="text-h6">
        <v-icon color="primary" class="mr-2">mdi-filmstrip-box-multiple</v-icon>
        Video Assistant
      </v-app-bar-title>
      <v-btn v-for="item in nav" :key="item.to" :to="item.to" variant="text"
             :prepend-icon="item.icon">{{ item.title }}</v-btn>
      <v-spacer />
      <v-menu v-model="menu">
        <template #activator="{ props }">
          <v-btn v-bind="props" icon="mdi-account-circle" size="large" />
        </template>
        <v-list density="compact" min-width="200">
          <v-list-item>
            <v-list-item-title>{{ me?.username }}</v-list-item-title>
            <v-list-item-subtitle>
              {{ me?.role === 'admin' ? 'administrador' : 'usuario' }}
              <span v-if="me?.ha_name"> · {{ me.ha_name }}</span>
            </v-list-item-subtitle>
          </v-list-item>
          <v-divider />
          <v-list-item @click="logout">
            <v-list-item-title>
              <v-icon class="mr-2">mdi-logout</v-icon>Salir
            </v-list-item-title>
          </v-list-item>
        </v-list>
      </v-menu>
    </v-app-bar>
    <v-container class="py-6">
      <router-view />
    </v-container>
  </v-main>
</template>
