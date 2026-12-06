<script setup>
import { ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import { gsettings } from '../lib/settings'
import { playPluginItem } from '../lib/players'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'

const { t, locale } = useI18n()
const router = useRouter()
const q = ref('')
const items = ref([])
const searched = ref(false)
const loading = ref(false)
const detail = ref(null)
const broken = ref(new Set())
// plugins: fan-out en paralelo al Plex nativo — cada proveedor es un grupo con
// el mismo trato (fila con miniatura); un plugin lento o caído no retarda ni
// tapa lo nativo
const pluginGroups = ref([])
const pluginsLoading = ref(false)
const pdetail = ref(null)   // {item, provider, pluginId} ficha de plugin abierta
const k = (r) => r.kind === 'airing'
  ? `a-${r.src_id}-${r.channel_id}-${r.start}`
  : `${r.library_id}-${r.ratingKey}`

let deb = null
watch(q, () => {
  clearTimeout(deb)
  deb = setTimeout(run, 400)
})

async function run() {
  const s = q.value.trim()
  if (!s) {
    items.value = []
    pluginGroups.value = []
    searched.value = false
    return
  }
  loading.value = true
  try {
    const d = await api.get(`/api/search?q=${encodeURIComponent(s)}`)
    items.value = d.items
  } catch {
    items.value = []
  } finally {
    loading.value = false
    searched.value = true
  }
  runPlugins(s)   // sin bloquear lo nativo: los grupos de plugin salen cuando estén
}

async function runPlugins(s) {
  pluginGroups.value = []
  pluginsLoading.value = true
  try {
    const gs = await api.get(`/api/plugins/search?q=${encodeURIComponent(s)}&limit=8`)
    if (q.value.trim() !== s) return   // mientras tanto escribieron otra consulta
    pluginGroups.value = (gs || []).filter((g) => (g.items || []).length)
  } catch { /* sin plugins instalados o todos caídos: nada que sumar */ }
  finally { if (q.value.trim() === s) pluginsLoading.value = false }
}

function pluginSub(it) {
  if (it.live) return it.epg?.now?.titulo || it.channel || t('search.live')
  return [it.program, it.program_type].filter(Boolean).join(' • ')
}

async function playP(g, it) {
  // proveedor con ficha (detail): la abre; sin ella, reproduce directo (live).
  // La ficha respeta el ajuste global movieDetail: página o ventana, igual
  // que las pelis de Plex.
  if (g.detail) {
    if (gsettings.value.movieDetail !== 'popup')
      return router.push({ path: `/plugin-ficha/${g.plugin_id}/${g.provider}`,
                           query: { ref: it.ref } })
    pdetail.value = { item: it, provider: g.provider, pluginId: g.plugin_id }
    return
  }
  try {
    await playPluginItem(g.provider, it)
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: t('play.sendFailed', { error: e.message || String(e) }),
    }))
  }
}

function fmtWhen(iso) {
  return new Date(iso).toLocaleString(locale.value,
    { weekday: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
function subFor(r) {
  if (r.kind === 'airing')
    return [r.channel || t('search.tv'), fmtWhen(r.start)].join(' • ')
  const bits = [r.library_title, r.year, fmtDuration(r.duration)]
  if (r.kind === 'episode') bits.splice(1, 0, r.grandparentTitle)
  return bits.filter(Boolean).join(' • ')
}
function open(r) {
  // la ficha que toque: serie a página (como en /series), peli y emisión
  // según el ajuste global movieDetail (pantalla completa o ventana), y
  // emisión IPTV con su ficha a pantalla completa (canal + TMDB si lo hay)
  if (r.kind === 'airing')
    return router.push(`/airing/${r.src_id}/${r.channel_id}`
                       + `/${Math.floor(new Date(r.start).getTime() / 1000)}`)
  if (r.kind === 'show') return router.push(`/series/${r.library_id}/${r.ratingKey}`)
  if (gsettings.value.movieDetail !== 'popup')
    return router.push(`/movie/${r.library_id}/${r.ratingKey}`)
  detail.value = { libId: r.library_id, ratingKey: r.ratingKey }
}
</script>

<template>
  <div>
    <v-text-field v-model="q" :placeholder="t('search.placeholder')"
                  variant="outlined" density="compact" hide-details
                  prepend-inner-icon="mdi-magnify" clearable autofocus
                  style="max-width: 420px" />

    <v-progress-linear v-if="loading" indeterminate color="primary" class="mt-2" />

    <div v-if="items.length" class="rows mt-2">
      <div v-for="r in items" :key="k(r)" class="row" @click="open(r)">
        <div class="row-thumb">
          <img v-if="r.kind === 'airing' && r.logo_id && !broken.has(k(r))"
               class="tv" :src="`/api/darr/${r.src_id}/logo/${r.logo_id}`"
               loading="lazy" :alt="r.channel" @error="broken.add(k(r))" />
          <v-icon v-else-if="r.kind === 'airing'" size="26"
                  color="#6d6d6d">mdi-television-classic</v-icon>
          <img v-else-if="r.thumb && !broken.has(k(r))" :src="imgUrl(r.library_id, r.thumb)"
               loading="lazy" :alt="r.title" @error="broken.add(k(r))" />
        </div>
        <div class="row-text">
          <div class="row-title">{{ r.title }}</div>
          <div class="row-sub">{{ subFor(r) }}</div>
        </div>
      </div>
    </div>

    <!-- plugins: un grupo por proveedor, misma fila que lo nativo -->
    <template v-for="g in pluginGroups" :key="g.provider">
      <div class="section-head mt-3">
        <v-icon size="15" class="mr-1" color="primary">mdi-puzzle-outline</v-icon>
        <span>{{ g.title }}</span>
      </div>
      <div class="rows">
        <div v-for="(it, i) in g.items" :key="`${g.provider}-${it.ref}-${i}`"
             class="row" @click="playP(g, it)">
          <div class="row-thumb">
            <img v-if="it.poster && !broken.has(`${g.provider}-${it.ref}`)" :src="it.poster"
                 loading="lazy" :alt="it.title"
                 @error="broken.add(`${g.provider}-${it.ref}`)" />
            <v-icon v-else size="26" color="#6d6d6d">mdi-television-classic</v-icon>
          </div>
          <div class="row-text">
            <div class="row-title">{{ it.title }}</div>
            <div class="row-sub">{{ pluginSub(it) }}</div>
          </div>
        </div>
      </div>
    </template>

    <div v-if="pluginsLoading"
         class="text-body-2 text-medium-emphasis mt-4 d-flex align-center" style="gap: 8px">
      <v-progress-circular indeterminate :size="14" :width="2" />
      {{ t('search.pluginsLoading') }}
    </div>

    <div v-else-if="searched && !loading && !items.length && !pluginGroups.length"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.noResults') }}
    </div>
    <div v-else-if="!searched"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('search.hint') }}
    </div>

    <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
    <PluginDetailDialog :open="!!pdetail" :item="pdetail?.item"
                        :provider="pdetail?.provider" :plugin-id="pdetail?.pluginId"
                        @update:open="pdetail = null" />
  </div>
</template>

<style scoped>
.section-head { display: flex; align-items: center; }
.rows { display: flex; flex-direction: column; }
.row {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 6px 8px;
  border-radius: 8px;
  cursor: pointer;
  min-width: 0;
}
.row:hover { background: rgba(var(--v-theme-on-surface), 0.05); }
.row-thumb {
  width: 48px; height: 48px; flex: none;
  border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface));
}
.row-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.row-thumb img.tv { object-fit: contain; padding: 4px; }
.row-thumb .v-icon { width: 100%; height: 100%; display: flex;
  align-items: center; justify-content: center; }
.row-text { min-width: 0; }
.row-title {
  font-size: 14.5px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.row-sub {
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.62);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
</style>
