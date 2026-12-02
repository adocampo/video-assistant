<script setup>
import { computed, onMounted, onUnmounted, ref, watchEffect } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { toolbarMenu } from '../lib/toolbar'
import PreheatConfig from '../components/PreheatConfig.vue'

const { t } = useI18n()
const router = useRouter()
const libs = ref([])
const snackbar = ref({ show: false, text: '', color: 'green' })
function toast(text, color = 'green') { snackbar.value = { show: true, text, color } }

// vista lista/miniaturas, como en los catálogos (persistida)
const view = ref(localStorage.getItem('vass-libraries-view') || 'grid')
function setView(v) { view.value = v; localStorage.setItem('vass-libraries-view', v) }
const menuItems = computed(() => [
  { icon: 'mdi-view-grid-outline', label: t('series.viewMode'), children: [
    { label: t('series.viewList'), checked: view.value === 'list', onClick: () => setView('list') },
    { label: t('series.viewGrid'), checked: view.value === 'grid', onClick: () => setView('grid') },
  ] },
])
watchEffect(() => { toolbarMenu.value = { items: menuItems.value } })

onMounted(async () => {
  libs.value = await api.get('/api/libraries')
})
onUnmounted(() => { toolbarMenu.value = null })

function open(l) {
  router.push(l.kind === 'movie' ? `/library/movies?lib=${l.id}`
                                 : `/library/shows?lib=${l.id}`)
}

// --- precalentado por librería ---
const PH_DEFAULT = { enabled: false, mode: 'new', schedule: 'night',
                     start: '02:00', end: '07:00', lang: 'es', prio: 0 }
const phDlg = ref(null) // {lib, cfg, busy}
function openPh(l) {
  phDlg.value = { lib: l, cfg: { ...PH_DEFAULT, ...(l.preheat || {}) }, busy: false }
}
async function savePh() {
  const d = phDlg.value
  d.busy = true
  try {
    const r = await api.put(`/api/libraries/${d.lib.id}/preheat`, d.cfg)
    d.lib.preheat = r.preheat
    phDlg.value = null
    toast(t('sourceDetail.saved'))
  } catch (e) {
    toast(e.message || String(e), 'error')
  } finally {
    d.busy = false
  }
}
</script>

<template>
  <div>
    <v-snackbar v-model="snackbar.show" timeout="3000" location="bottom right"
                :color="snackbar.color" timer="#1e7d37">
      <div class="d-flex align-center" style="gap: 8px">
        <v-icon size="18">
          {{ snackbar.color === 'green' ? 'mdi-check-circle-outline'
             : 'mdi-alert-circle-outline' }}
        </v-icon>
        <span>{{ snackbar.text }}</span>
      </div>
    </v-snackbar>

    <div v-if="!libs.length" class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('mylibs.empty') }}
      <router-link to="/settings/sources" class="text-primary ms-1">
        {{ t('mylibs.goSources') }}
      </router-link>
    </div>
    <div v-else :class="view === 'list' ? 'lib-list' : 'lib-grid'">
      <v-card v-for="l in libs" :key="l.id" variant="flat"
              :class="view === 'list' ? 'lib-row' : 'lib-card'" @click="open(l)">
        <div class="d-flex align-center" style="gap: 14px">
          <v-avatar color="surface-variant" size="44">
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
              <span v-if="l.preheat?.enabled" class="ph-on">
                · {{ t('preheat.title') }}
                <v-icon size="12">mdi-subtitles</v-icon>
              </span>
            </div>
          </div>
          <v-spacer />
          <v-btn icon variant="text" size="small" :title="t('preheat.title')"
                 @click.stop="openPh(l)">
            <v-icon size="18">mdi-cog-outline</v-icon>
          </v-btn>
          <v-icon size="18" color="#a0a0a0">mdi-chevron-right</v-icon>
        </div>
      </v-card>
    </div>

    <!-- config de precalentado de la librería -->
    <v-dialog :model-value="!!phDlg" max-width="560"
              @update:model-value="phDlg = null">
      <v-card v-if="phDlg" variant="flat" color="surface" class="pa-2">
        <v-card-title class="text-h6">{{ phDlg.lib.title }}</v-card-title>
        <v-card-text>
          <PreheatConfig :cfg="phDlg.cfg" />
        </v-card-text>
        <v-card-actions class="justify-end">
          <v-btn variant="text" @click="phDlg = null">{{ t('common.cancel') }}</v-btn>
          <v-btn color="primary" variant="flat" :loading="phDlg.busy" @click="savePh">
            {{ t('common.save') }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>

<style scoped>
.lib-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(280px, 100%), 1fr));
  gap: 14px;
}
.lib-card {
  background: rgb(var(--v-theme-surface)) !important;
  border-radius: 12px !important;
  padding: 16px;
  cursor: pointer;
  transition: background 0.15s;
}
.lib-card:hover { background: #2a2a2a !important; }
.lib-list { display: flex; flex-direction: column; gap: 2px; }
.lib-row {
  background: transparent !important;
  border-radius: 8px !important;
  padding: 10px 14px;
  cursor: pointer;
}
.lib-row:hover { background: #ffffff0f !important; }
.ph-on { color: #8fd19e; white-space: nowrap; }
</style>
