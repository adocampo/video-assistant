<script setup>
// Rejilla de un proveedor de plugin navegable (fuente más en Browse): el
// proveedor pone el browse(), nosotros solo pintamos items {ref,title,poster…}
// y al pulsar se reproduce vía el target kind='plugin'. Sin trato especial por
// proveedor: lo mismo sirve a tve_live que a lo que venga.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarMenu, toolbarCrumb } from '../lib/toolbar'
import { gsettings } from '../lib/settings'
import { playPluginItem } from '../lib/players'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const provider = computed(() => route.params.provider)

const title = ref('')
const me = ref({ detail: false, pluginId: '' })   // ficha de proveedor (si tiene)
const pdetail = ref(null)
const items = ref([])
const loading = ref(false)
const more = ref(false)          // el proveedor pagina y la página venía llena
const loadingMore = ref(false)
const fetched = ref(0)           // items crudos recibidos: el offset de verdad
const q = ref('')
const broken = ref(new Set())
const snackbar = ref({ show: false, text: '' })
function toast(text) { snackbar.value = { show: true, text } }

const idOf = (it, i) => `${it.ref}-${i}`

function subFor(it) {
  if (it.live) return it.epg?.now?.titulo || it.channel || t('search.live')
  return [it.program, it.program_type].filter(Boolean).join(' • ')
}

async function load() {
  loading.value = true
  try {
    const d = await api.get(`/api/plugins/browse/${encodeURIComponent(provider.value)}`
      + `?q=${encodeURIComponent(q.value.trim())}&limit=100&offset=0`)
    items.value = d.items || []
    fetched.value = (d.items || []).length
    more.value = !!d.more
  } catch (e) {
    items.value = []
    more.value = false
    toast(e.message || String(e))
  } finally {
    loading.value = false
  }
}

// «cargar más»: la siguiente página del proveedor (browse pagina por offset
// cuando el plugin lo soporta; el backend lo sabe y lo dice en `more`)
async function loadMore() {
  if (loadingMore.value || loading.value) return
  loadingMore.value = true
  try {
    const d = await api.get(`/api/plugins/browse/${encodeURIComponent(provider.value)}`
      + `?q=${encodeURIComponent(q.value.trim())}&limit=100&offset=${fetched.value}`)
    const have = new Set(items.value.map((it) => it.ref))
    const fresh = (d.items || []).filter((it) => !have.has(it.ref))
    fetched.value += (d.items || []).length
    items.value = [...items.value, ...fresh]
    more.value = !!d.more
  } catch (e) {
    toast(e.message || String(e))
  } finally {
    loadingMore.value = false
  }
}

let deb = null
watch(q, () => { clearTimeout(deb); deb = setTimeout(load, 400) })

async function play(it) {
  // proveedor con ficha: la abre (respeta el ajuste global movieDetail,
  // como las pelis de Plex); sin ella, reproduce directo (live)
  if (me.value.detail) {
    if (gsettings.value.movieDetail !== 'popup')
      return router.push({ path: `/plugin-ficha/${me.value.pluginId}/${provider.value}`,
                           query: { ref: it.ref } })
    pdetail.value = { item: it, provider: provider.value, pluginId: me.value.pluginId }
    return
  }
  try {
    await playPluginItem(provider.value, it)
  } catch (e) {
    toast(e.message || String(e))
  }
}

let myMenu = null
let myCrumb = ''
let disposed = false
onMounted(async () => {
  // el título sale de la misma lista de fuentes (kind=plugin) que nos trajo aquí
  const browsable = await api.get('/api/browse').catch(() => [])
  const me2 = browsable.find((r) => r.kind === 'plugin' && r.id === provider.value)
  title.value = me2?.title || provider.value
  me.value = { detail: !!me2?.detail, pluginId: me2?.plugin_id || '' }
  myCrumb = title.value
  if (!disposed) toolbarCrumb.value = myCrumb
  await load()
})
onUnmounted(() => {
  disposed = true
  clearTimeout(deb)
  if (toolbarMenu.value === myMenu) toolbarMenu.value = null
  if (toolbarCrumb.value === myCrumb) toolbarCrumb.value = ''
})
</script>

<template>
  <div>
    <v-snackbar v-model="snackbar.show" timeout="3000" location="bottom right"
                timer="#1e7d37">
      <div class="d-flex align-center" style="gap: 8px">
        <v-icon size="18">mdi-information-outline</v-icon>
        <span>{{ snackbar.text }}</span>
      </div>
    </v-snackbar>

    <v-text-field v-model="q" density="compact" variant="outlined" hide-details
                  class="mb-4" :placeholder="t('search.placeholder')"
                  prepend-inner-icon="mdi-magnify" clearable />

    <v-progress-linear v-if="loading" indeterminate color="primary" class="mb-2" />

    <div class="tiles">
      <div v-for="(it, i) in items" :key="idOf(it, i)" class="tile" @click="play(it)">
        <div class="tile-img" :class="it.live ? 'wide' : 'tall'">
          <img v-if="it.poster && !broken.has(idOf(it, i))" :src="it.poster"
               loading="lazy" :alt="it.title" @error="broken.add(idOf(it, i))" />
          <div v-else class="tile-fallback">
            <v-icon size="44" color="#6d6d6d">mdi-television-classic</v-icon>
          </div>
          <div v-if="it.live" class="tile-live">{{ t('search.live') }}</div>
        </div>
        <div class="tile-title text-truncate">{{ it.title }}</div>
        <div class="tile-sub text-truncate">{{ subFor(it) }}</div>
      </div>
    </div>

    <div v-if="!loading && !items.length"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.empty') }}
    </div>

    <div v-if="more && !loading" class="text-center mt-6">
      <v-btn variant="tonal" color="primary" :loading="loadingMore" @click="loadMore">
        {{ t('browse.loadMore') }}
      </v-btn>
    </div>

    <PluginDetailDialog :open="!!pdetail" :item="pdetail?.item"
                        :provider="pdetail?.provider" :plugin-id="pdetail?.pluginId"
                        @update:open="pdetail = null" />
  </div>
</template>

<style scoped>
.tiles {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(180px, 46vw), 1fr));
  gap: 22px 16px;
}
.tile { cursor: pointer; min-width: 0; }
.tile-img {
  position: relative;
  border-radius: 10px;
  overflow: hidden;
  background: rgb(var(--v-theme-surface));
  border: 1px solid rgba(var(--v-theme-on-surface), 0.08);
  transition: transform 0.15s, box-shadow 0.15s;
}
.tile-img.tall { aspect-ratio: 2 / 3; }
.tile-img.wide { aspect-ratio: 16 / 9; }
.tile:hover .tile-img {
  transform: translateY(-2px);
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.tile-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.tile-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
}
.tile-live {
  position: absolute; top: 8px; left: 8px;
  font-size: 10px; font-weight: 700; letter-spacing: 0.06em;
  background: #c62828; color: #fff; padding: 2px 6px; border-radius: 4px;
}
.tile-title { margin-top: 8px; font-size: 13.5px; line-height: 1.3; }
.tile-sub {
  font-size: 11.5px; line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.62);
}
</style>
