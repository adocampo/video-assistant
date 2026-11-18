<script setup>
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { imgUrl, fmtDuration } from '../lib/plex'

const props = defineProps({
  open: Boolean,
  target: Object, // { libId, ratingKey }
})
const emit = defineEmits(['update:open'])

const { t } = useI18n()
const stack = ref([]) // frames: item | show+seasons | season+episodes
const loading = ref(false)
const broken = ref(new Set())

async function frameForItem(libId, ratingKey) {
  const d = await api.get(`/api/libraries/${libId}/item/${ratingKey}`)
  if (d.kind === 'show' && !d.leaf) {
    const seasons = await api.get(`/api/libraries/${libId}/children/${ratingKey}`)
    return { type: 'show', libId, item: d, seasons }
  }
  return { type: 'item', libId, item: d }
}

async function openTarget() {
  if (!props.target) return
  loading.value = true
  stack.value = []
  try {
    stack.value = [await frameForItem(props.target.libId, props.target.ratingKey)]
  } catch {
    stack.value = []
  } finally {
    loading.value = false
  }
}
watch(() => [props.open, props.target], openTarget)

function close() { emit('update:open', false) }
function back() { stack.value.pop() }

async function openSeason(season) {
  loading.value = true
  try {
    const episodes = await api.get(
      `/api/libraries/${stack.value[0].libId}/children/${season.ratingKey}`)
    stack.value.push({ type: 'season', libId: stack.value[0].libId,
                       show: stack.value[0].item, season, episodes })
  } finally {
    loading.value = false
  }
}
async function openEpisode(ep) {
  loading.value = true
  try {
    stack.value.push(await frameForItem(stack.value[0].libId, ep.ratingKey))
  } finally {
    loading.value = false
  }
}

const frame = () => stack.value[stack.value.length - 1]
const head = () => {
  const f = frame()
  if (!f) return {}
  return f.type === 'season' ? f.season : f.item
}
const parts = () => {
  const it = frame()?.type === 'item' ? frame().item : null
  return (it?.media || []).flatMap((m) => m.parts || [])
}
const audios = () => parts().flatMap((p) => p.audio_streams || [])
const subs = () => parts().flatMap((p) => p.subtitle_streams || [])
</script>

<template>
  <v-dialog :model-value="open" max-width="860" @update:model-value="close">
    <v-card variant="flat" color="grey-darken-4" class="detail-card">
      <div class="detail-head">
        <v-btn v-if="stack.length > 1" icon variant="text" size="small"
               :title="t('common.back')" @click="back">
          <v-icon>mdi-arrow-left</v-icon>
        </v-btn>
        <v-spacer />
        <v-btn icon variant="text" size="small" :title="t('detail.close')" @click="close">
          <v-icon>mdi-close</v-icon>
        </v-btn>
      </div>

      <v-progress-linear v-if="loading" indeterminate color="primary" />

      <div v-if="frame()" class="detail-body">
        <!-- póster -->
        <div class="detail-poster">
          <img v-if="head().thumb && !broken.has(String(head().ratingKey))"
               :src="imgUrl(frame().libId, head().thumb)" loading="lazy"
               :alt="head().title"
               @error="broken.add(String(head().ratingKey))" />
          <div v-else class="poster-fallback"><v-icon size="40">mdi-filmstrip</v-icon></div>
        </div>

        <!-- info -->
        <div class="detail-info">
          <div class="text-h5 detail-title">{{ head().title }}</div>
          <div class="text-body-2 text-medium-emphasis detail-meta">
            <span v-if="head().year">{{ head().year }}</span>
            <span v-if="head().parentIndex && frame().type === 'item'">
              · {{ t('detail.season') }} {{ head().parentIndex }}
              {{ head().index != null ? `· E${head().index}` : '' }}
            </span>
            <span v-if="head().duration">· {{ fmtDuration(head().duration) }}</span>
            <span v-if="head().contentRating">· {{ head().contentRating }}</span>
          </div>
          <div v-if="head().genre?.length" class="d-flex flex-wrap ga-1 mt-2">
            <v-chip v-for="g in head().genre" :key="g" size="small" variant="tonal">
              {{ g }}
            </v-chip>
          </div>
          <p v-if="head().summary" class="text-body-2 detail-summary">{{ head().summary }}</p>

          <!-- pistas de audio / subtítulos -->
          <template v-if="frame().type === 'item'">
            <template v-if="audios().length">
              <div class="stream-head">{{ t('detail.audio') }}</div>
              <div v-for="(a, i) in audios()" :key="'a' + i" class="stream-row">
                <span class="stream-lang">{{ (a.languageTag || a.language || '?').toUpperCase() }}</span>
                <span class="stream-codec">{{ (a.codec || '').toUpperCase() }}</span>
                <span v-if="a.channels" class="stream-ch">
                  {{ a.channels - (a.channels >= 6 ? 1 : 0) }}.{{ a.channels >= 6 ? 1 : 0 }}
                </span>
                <span class="stream-title text-truncate">{{ a.title }}</span>
                <v-chip v-if="a.selected" size="x-small" color="primary" variant="tonal">
                  {{ t('detail.selected') }}
                </v-chip>
                <v-chip v-else-if="a.default" size="x-small" variant="outlined">
                  {{ t('detail.default') }}
                </v-chip>
              </div>
            </template>
            <template v-if="subs().length">
              <div class="stream-head">{{ t('detail.subtitles') }}</div>
              <div v-for="(s, i) in subs()" :key="'s' + i" class="stream-row">
                <span class="stream-lang">{{ (s.languageTag || s.language || '?').toUpperCase() }}</span>
                <span class="stream-codec">{{ (s.codec || '').toUpperCase() }}</span>
                <span class="stream-title text-truncate">{{ s.title }}</span>
                <v-chip v-if="s.forced" size="x-small" variant="outlined">
                  {{ t('detail.forced') }}
                </v-chip>
                <v-chip v-if="s.selected" size="x-small" color="primary" variant="tonal">
                  {{ t('detail.selected') }}
                </v-chip>
              </div>
            </template>
            <div v-if="!audios().length && !subs().length"
                 class="text-body-2 text-medium-emphasis mt-4">
              {{ t('detail.noStreams') }}
            </div>
          </template>

          <!-- temporadas de una serie -->
          <template v-if="frame().type === 'show'">
            <div class="stream-head">{{ t('detail.seasons') }}</div>
            <div v-for="s in frame().seasons" :key="s.ratingKey" class="row-click"
                 @click="openSeason(s)">
              <v-icon size="18" class="mr-2">mdi-television-classic</v-icon>
              <span>{{ s.title }}</span>
              <v-spacer />
              <v-icon size="16">mdi-chevron-right</v-icon>
            </div>
          </template>

          <!-- episodios de una temporada -->
          <template v-if="frame().type === 'season'">
            <div class="stream-head">{{ frame().season.title }}</div>
            <div v-for="e in frame().episodes" :key="e.ratingKey" class="row-click"
                 @click="openEpisode(e)">
              <span class="ep-num">{{ e.index }}</span>
              <span class="text-truncate">{{ e.title }}</span>
              <v-spacer />
              <span class="text-caption text-medium-emphasis">
                {{ fmtDuration(e.duration) }}
              </span>
              <v-icon size="16">mdi-chevron-right</v-icon>
            </div>
          </template>
        </div>
      </div>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.detail-card { border-radius: 12px !important; overflow: hidden; }
.detail-head { display: flex; align-items: center; padding: 8px 12px 0; }
.detail-body { display: flex; gap: 24px; padding: 8px 24px 24px; }
.detail-poster {
  flex: none;
  width: 180px;
  aspect-ratio: 2 / 3;
  border-radius: 8px;
  overflow: hidden;
  background: #181818;
}
.detail-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.detail-info { min-width: 0; flex: 1; }
.detail-title { font-weight: 600; line-height: 1.2; }
.detail-meta { margin-top: 4px; display: flex; gap: 6px; flex-wrap: wrap; }
.detail-summary { margin-top: 12px; line-height: 1.5; color: #c9c9c9; }
.stream-head {
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: #a0a0a0;
  margin: 18px 0 6px;
}
.stream-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 5px 8px;
  border-radius: 6px;
  font-size: 13px;
}
.stream-row:nth-child(odd) { background: rgba(255, 255, 255, 0.03); }
.stream-lang { font-weight: 600; width: 34px; flex: none; }
.stream-codec { color: #a0a0a0; width: 52px; flex: none; }
.stream-ch { color: #a0a0a0; width: 34px; flex: none; }
.stream-title { color: #c9c9c9; flex: 1; min-width: 0; }
.row-click {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 8px;
  border-radius: 8px;
  cursor: pointer;
  font-size: 14px;
}
.row-click:hover { background: rgba(255, 255, 255, 0.06); }
.ep-num {
  width: 26px;
  color: #a0a0a0;
  font-variant-numeric: tabular-nums;
}
</style>
