<script setup>
// The full grid behind the home's streaming row («Ver más», the owner
// 27-dic): every lending service's showcase at its deeper page — a real
// browse, not the row's taste. A click opens the plugin's own ficha, the
// same card the row opens; the service's name rides under the poster.
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'
import { toolbarTitle, toolbarIcon } from '../lib/toolbar'

const { t, locale } = useI18n()
const router = useRouter()
const items = ref([])
const loading = ref(true)
let disposed = false

async function load() {
  loading.value = true
  try {
    const d = await api.get('/api/discover/plugins/all', { lang: locale.value })
    if (!disposed) items.value = Array.isArray(d?.items) ? d.items : []
  } catch {
    if (!disposed) items.value = []
  } finally {
    if (!disposed) loading.value = false
  }
}
onMounted(() => {
  toolbarTitle.value = t('discover.seeAllTitle')
  toolbarIcon.value = 'mdi-postage-stamp'
  load()
})
onUnmounted(() => { disposed = true })
watch(locale, load)

function go(it) {
  const d = it.detail || {}
  if (d.page !== 'plugin') return
  const q = { ref: d.ref, title: it.title }
  if (it.poster_url) q.poster = it.poster_url
  if (it.subtitle) q.channel = it.subtitle
  router.push({ path: `/plugin-ficha/${d.plugin}/${d.provider}`, query: q })
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <div v-if="items.length" class="pop-grid">
      <div v-for="(it, i) in items" :key="i" class="pop-card" @click="go(it)">
        <div class="pop-poster">
          <img v-if="it.poster_url" :src="it.poster_url" loading="lazy"
               :alt="it.title" @error="it.poster_url = ''" />
          <div v-else class="pop-fallback">
            <v-icon size="30">mdi-image-outline</v-icon>
          </div>
        </div>
        <div class="pop-title text-truncate" :title="it.title">{{ it.title }}</div>
        <div class="pop-sub text-truncate">{{ it.subtitle }}</div>
      </div>
    </div>

    <div v-if="!loading && !items.length" class="pop-empty text-medium-emphasis">
      <v-icon size="46" class="mb-3">mdi-postage-stamp</v-icon>
      <div>{{ t('discover.seeAllEmpty') }}</div>
    </div>
  </div>
</template>

<style scoped>
.pop-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 18px 16px;
}
.pop-card { cursor: pointer; min-width: 0; }
.pop-poster {
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  transition: transform .15s, box-shadow .15s;
}
.pop-card:hover .pop-poster { transform: translateY(-2px); box-shadow: 0 6px 18px #00000080; }
.pop-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.pop-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.pop-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.pop-sub { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
.pop-empty { margin-top: 64px; text-align: center; }
</style>
