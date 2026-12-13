<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl } from '../lib/plex'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'

const props = defineProps({ kind: String }) // movie | show | undefined = todas
const { t } = useI18n()
const route = useRoute()
const router = useRouter()

const libs = ref([])        // librerías añadidas de este tipo
const activeLib = ref(null) // null = todas
const items = ref([])
const total = ref(0)
const loading = ref(false)
const q = ref('')
const detail = ref(null)    // { libId, ratingKey }
const broken = ref(new Set())
const sentinel = ref(null)

const PAGE = 60
const hasMore = computed(() => !q.value && items.value.length < total.value)
const targetLibs = computed(() =>
  activeLib.value ? libs.value.filter((l) => l.id === activeLib.value) : libs.value)

async function fetchPage(start) {
  const pages = targetLibs.value.map(async (l) => {
    const d = await api.get(
      `/api/libraries/${l.id}/items?start=${start}&size=${PAGE}`)
    for (const it of d.items) it.library_id = l.id
    return { items: d.items, total: d.total }
  })
  const res = await Promise.all(pages)
  return {
    items: res.flatMap((r) => r.items),
    total: res.reduce((s, r) => s + r.total, 0),
  }
}

async function searchAll() {
  const d = await api.get(`/api/search?q=${encodeURIComponent(q.value)}`)
  let out = d.items
  if (activeLib.value) out = out.filter((i) => i.library_id === activeLib.value)
  return out
}

async function load() {
  loading.value = true
  start = 0
  try {
    if (q.value.trim()) {
      items.value = await searchAll()
      total.value = items.value.length
    } else {
      const d = await fetchPage(0)
      items.value = d.items
      total.value = d.total
    }
  } catch {
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

let start = 0
async function loadMore() {
  if (loading.value || !hasMore.value) return
  loading.value = true
  try {
    start += PAGE
    const d = await fetchPage(start)
    items.value.push(...d.items)
    total.value = d.total
  } catch {
    start -= PAGE
  } finally {
    loading.value = false
  }
}

// buscador con debounce
let deb = null
watch(q, () => {
  clearTimeout(deb)
  deb = setTimeout(load, 400)
})
watch(activeLib, load)

function setLib(id) {
  activeLib.value = id
  const { lib, ...rest } = route.query
  router.replace({ query: id ? { ...rest, lib: String(id) } : rest })
}

// scroll infinito
let io = null
async function init() {
  libs.value = (await api.get('/api/libraries'))
    .filter((l) => !props.kind || l.kind === props.kind)
  const qLib = Number(route.query.lib)
  if (qLib && libs.value.some((l) => l.id === qLib)) activeLib.value = qLib
  await load()
}
onMounted(async () => {
  await init()
  await nextTick()
  io = new IntersectionObserver((entries) => {
    if (entries[0].isIntersecting) loadMore()
  })
  if (sentinel.value) io.observe(sentinel.value)
})
// movies ↔ shows reutilizan el componente (misma ruta con otro prop): sin
// esto el onMounted no se repite y la vista se queda con la librería vieja
watch(() => props.kind, async () => {
  const { lib, ...rest } = route.query
  router.replace({ query: rest })
  activeLib.value = null
  q.value = ''
  await init()
})
onUnmounted(() => { io?.disconnect(); clearTimeout(deb) })

function openItem(it) {
  detail.value = { libId: it.library_id, ratingKey: it.ratingKey }
}
</script>

<template>
  <div>
    <!-- filtros: buscador + selector de librería -->
    <div class="d-flex align-center flex-wrap mb-4" style="gap: 12px">
      <v-text-field v-model="q" :placeholder="t('browse.searchPlaceholder')"
                    variant="outlined" density="compact" hide-details
                    prepend-inner-icon="mdi-magnify" clearable
                    style="max-width: 340px" />
      <template v-if="libs.length > 1">
        <v-chip color="primary" :variant="!activeLib ? 'flat' : 'outlined'" size="small"
                @click="setLib(null)">
          {{ t('browse.allLibraries') }}
        </v-chip>
        <v-chip v-for="l in libs" :key="l.id" size="small" color="primary"
                :variant="activeLib === l.id ? 'flat' : 'outlined'"
                @click="setLib(l.id)">
          {{ l.title }}
        </v-chip>
      </template>
    </div>

    <v-progress-linear v-if="loading && !items.length" indeterminate color="primary" />

    <!-- rejilla de pósters -->
    <div v-if="items.length" class="poster-grid">
      <div v-for="it in items" :key="`${it.library_id}-${it.ratingKey}`"
           class="poster-card" @click="openItem(it)">
        <div class="poster-img">
          <img v-if="it.thumb && !broken.has(`${it.library_id}-${it.ratingKey}`)"
               :src="imgUrl(it.library_id, it.thumb)" loading="lazy" :alt="it.title"
               @error="broken.add(`${it.library_id}-${it.ratingKey}`)" />
          <div v-else class="poster-fallback">
            <v-icon size="30">
              {{ it.kind === 'movie' ? 'mdi-filmstrip' : 'mdi-television-classic' }}
            </v-icon>
          </div>
        </div>
        <div class="poster-title text-truncate">{{ it.title }}</div>
        <div v-if="it.year" class="poster-year">{{ it.year }}</div>
      </div>
    </div>

    <div v-else-if="!loading" class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ q ? t('browse.noResults') : t('browse.empty') }}
      <router-link v-if="!q" to="/settings/sources" class="text-primary ms-1">
        {{ t('browse.goSources') }}
      </router-link>
    </div>

    <!-- centinela de scroll infinito -->
    <div ref="sentinel" class="sentinel">
      <v-progress-linear v-if="loading && items.length" indeterminate color="primary" />
    </div>

    <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
  </div>
</template>

<style scoped>
.poster-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(150px, 46vw), 1fr));
  gap: 18px 14px;
}
.poster-card { cursor: pointer; min-width: 0; }
.poster-img {
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  transition: transform 0.15s, box-shadow 0.15s;
}
.poster-card:hover .poster-img {
  transform: translateY(-2px);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.poster-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.poster-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.poster-year { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
.sentinel { height: 24px; margin-top: 12px; }
</style>
