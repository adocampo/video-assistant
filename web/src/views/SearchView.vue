<script setup>
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'

const { t } = useI18n()
const q = ref('')
const items = ref([])
const searched = ref(false)
const loading = ref(false)
const detail = ref(null)
const broken = ref(new Set())
const k = (r) => `${r.library_id}-${r.ratingKey}`

let deb = null
watch(q, () => {
  clearTimeout(deb)
  deb = setTimeout(run, 400)
})

async function run() {
  const s = q.value.trim()
  if (!s) {
    items.value = []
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
}

function subFor(r) {
  const bits = [r.library_title, r.year, fmtDuration(r.duration)]
  return bits.filter(Boolean).join(' • ')
}
function open(r) {
  if (r.kind === 'show') return // las series se exploran desde Browse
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
          <img v-if="r.thumb && !broken.has(k(r))" :src="imgUrl(r.library_id, r.thumb)"
               loading="lazy" :alt="r.title" @error="broken.add(k(r))" />
        </div>
        <div class="row-text">
          <div class="row-title">{{ r.title }}</div>
          <div class="row-sub">{{ subFor(r) }}</div>
        </div>
      </div>
    </div>

    <div v-else-if="searched && !loading"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('browse.noResults') }}
    </div>
    <div v-else-if="!searched"
         class="text-body-2 text-medium-emphasis mt-8 text-center">
      {{ t('search.hint') }}
    </div>

    <ItemDetailDialog :open="!!detail" :target="detail" @update:open="detail = null" />
  </div>
</template>

<style scoped>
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
.row:hover { background: rgba(255, 255, 255, 0.05); }
.row-thumb {
  width: 48px; height: 48px; flex: none;
  border-radius: 6px; overflow: hidden; background: #232323;
}
.row-thumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.row-text { min-width: 0; }
.row-title {
  font-size: 14.5px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.row-sub {
  font-size: 12.5px;
  color: #a0a0a0;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
</style>
