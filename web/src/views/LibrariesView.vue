<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'

const { t } = useI18n()
const router = useRouter()
const libs = ref([])

onMounted(async () => {
  libs.value = await api.get('/api/libraries')
})

function open(l) {
  router.push(l.kind === 'movie' ? `/library/movies?lib=${l.id}`
                                 : `/library/shows?lib=${l.id}`)
}
</script>

<template>
  <div>
    <div v-if="!libs.length" class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('mylibs.empty') }}
      <router-link to="/settings/sources" class="text-primary ms-1">
        {{ t('mylibs.goSources') }}
      </router-link>
    </div>
    <div v-else class="lib-grid">
      <v-card v-for="l in libs" :key="l.id" class="lib-card" variant="flat"
              @click="open(l)">
        <div class="d-flex align-center" style="gap: 14px">
          <v-avatar color="#282a2d" size="44">
            <v-icon size="22" :color="l.kind === 'movie' ? '#e5a00d' : '#42a5f5'">
              {{ l.kind === 'movie' ? 'mdi-filmstrip' : 'mdi-television-classic' }}
            </v-icon>
          </v-avatar>
          <div style="min-width: 0">
            <div class="text-truncate" style="font-size: 15px; font-weight: 500">
              {{ l.title }}
            </div>
            <div class="text-caption text-medium-emphasis">
              {{ l.server }} · {{ l.kind === 'movie' ? t('nav.movies') : t('nav.shows') }}
            </div>
          </div>
          <v-spacer />
          <v-icon size="18" color="#a0a0a0">mdi-chevron-right</v-icon>
        </div>
      </v-card>
    </div>
  </div>
</template>

<style scoped>
.lib-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 14px;
}
.lib-card {
  background: #232323 !important;
  border-radius: 12px !important;
  padding: 16px;
  cursor: pointer;
  transition: background 0.15s;
}
.lib-card:hover { background: #2a2a2a !important; }
</style>
