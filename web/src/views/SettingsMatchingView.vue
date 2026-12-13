<script setup>
import { onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { crumbs } from '../lib/toolbar'
import SectionCard from '../components/SectionCard.vue'

const { t } = useI18n()
crumbs.value = [{ title: t('settings.title'), to: '/settings' },
                { title: t('settings.system.title'), to: '/settings/system' },
                { title: t('system.matchTitle') }]

const clrBusy = ref(false)

async function clearMatchCache() {
  clrBusy.value = true
  try { await api.post('/api/settings/clear_match_cache', {}) }
  catch { /* no drama: the next reload will try again */ }
  finally { clrBusy.value = false }
}

// --- metadata warm-up: one button, and progress while it runs ---
const warm = ref({})
const warmBusy = ref(false)
let timer = null

async function refreshWarm() {
  try { warm.value = await api.get('/api/warmup') } catch { /* ignore */ }
}
async function startWarm() {
  warmBusy.value = true
  try { await api.post('/api/warmup', {}) }
  catch { /* if it was already running, the status will say so */ }
  await refreshWarm()
  warmBusy.value = false
  poll()
}
function poll() {
  clearInterval(timer)
  if (!warm.value.running) return
  timer = setInterval(async () => {
    await refreshWarm()
    if (!warm.value.running) clearInterval(timer)
  }, 2000)
}
refreshWarm().then(poll)
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <div class="mx-auto" style="max-width: 900px">
    <SectionCard icon="mdi-file-search-outline" color="#00acc1"
                 :title="t('system.matchTitle')" :desc="t('system.matchTitleDesc')">
      <div class="text-body-2 text-medium-emphasis mb-4">
        {{ t('system.matchTitleText') }}
      </div>
      <v-btn variant="tonal" color="primary" prepend-icon="mdi-broom"
             :loading="clrBusy" @click="clearMatchCache">
        {{ t('system.clearMatchCache') }}
      </v-btn>
      <div class="text-caption text-medium-emphasis mt-2">
        {{ t('system.clearMatchCacheDesc') }}
      </div>
    </SectionCard>

    <SectionCard class="mt-4" icon="mdi-rocket-launch-outline" color="#8e24aa"
                 :title="t('system.warmTitle')" :desc="t('system.warmTitleDesc')">
      <div class="text-body-2 text-medium-emphasis mb-4">
        {{ t('system.warmText') }}
      </div>
      <v-progress-linear v-if="warm.running" class="mb-2" rounded height="8"
                         color="primary" :indeterminate="!warm.total"
                         :model-value="warm.total ? 100 * warm.done / warm.total : 0" />
      <div v-if="warm.running" class="text-caption text-medium-emphasis mb-3">
        {{ warm.phase === 'libraries'
           ? t('system.warmLibs', { current: warm.current || '' })
           : t('system.warmOf', { done: warm.done, total: warm.total }) }}
      </div>
      <v-btn variant="tonal" color="primary" prepend-icon="mdi-rocket-launch-outline"
             :loading="warmBusy || warm.running" :disabled="warm.running"
             @click="startWarm">
        {{ t('system.warmButton') }}
      </v-btn>
      <div v-if="!warm.running && warm.finished"
           class="text-caption text-medium-emphasis mt-2">
        {{ t('system.warmDone', { series: warm.series || 0,
                                 movies: warm.movies || 0 }) }}
      </div>
    </SectionCard>
  </div>
</template>
