<script setup>
// Sección «media details» de las fichas: info del fichero (resolución, códec,
// tamaño, bitrate, contenedor) y las pistas de audio y subtítulos. Compartida
// por el popup y la ficha a pantalla completa para que se vean igual.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { streamLang } from '../lib/langs'
import { gsettings } from '../lib/settings'

const props = defineProps({
  media: { type: Array, default: () => [] },
  audios: { type: Array, default: () => [] },
  subs: { type: Array, default: () => [] },
  cachedSubs: { type: Set, default: () => new Set() },
  partialSubs: { type: Set, default: () => new Set() },
  subsBusy: Boolean,
})
defineEmits(['reprocess'])
const { t } = useI18n()

const PGS_SUBS = new Set(['hdmv_pgs_subtitle', 'pgs'])
const isPgs = (s) => PGS_SUBS.has(s?.codec)
// muchas ripificaciones no marcan el flag forced y lo dejan solo en el título
const subForced = (s) => s.forced || /forc|forz/i.test(s.title || '')
const anySubCached = () => props.subs.some((s) => props.cachedSubs.has(String(s.id)))
const anySubPartial = () => props.subs.some((s) => props.partialSubs.has(String(s.id)))

const fmtSize = (bytes) => {
  if (!bytes) return ''
  const gb = bytes / 1024 ** 3
  return gb >= 1 ? `${gb.toFixed(1)} GB` : `${Math.round(bytes / 1024 ** 2)} MB`
}
const resLabel = (h) => (h >= 4320 ? '8K' : h >= 2160 ? '4K' : h >= 1440 ? '1440p'
  : h >= 1080 ? '1080p' : h >= 720 ? '720p' : h >= 576 ? '576p' : h >= 480 ? '480p' : '')

// chips con lo que dice el primer Media (Plex) o la sonda de ffprobe (local)
const info = computed(() => {
  const m = props.media?.[0]
  if (!m) return []
  const out = []
  if (m.width && m.height) {
    const lbl = resLabel(m.height)
    out.push({ icon: 'mdi-resize',
               text: lbl && lbl !== `${m.height}p` ? `${lbl} · ${m.width}×${m.height}`
                                                   : `${m.width}×${m.height}` })
  }
  const v = (m.parts?.[0]?.video_streams || [])[0] || {}
  if (m.videoCodec) {
    let c = m.videoCodec.toUpperCase()
    if ((v.bitDepth || m.bitDepth) >= 10) c += ' 10-bit'
    if (v.hdr || m.hdr) c += ' HDR'
    out.push({ icon: 'mdi-code-braces', text: c })
  }
  const ar = m.aspectRatio || v.displayAspectRatio
  if (ar) out.push({ icon: 'mdi-aspect-ratio',
                     text: `${Number(ar).toFixed(2).replace(/0$/, '')}:1` })
  const p = m.parts?.[0]
  if (p?.size) out.push({ icon: 'mdi-content-save', text: fmtSize(p.size) })
  if (m.bitrate)
    out.push({ icon: 'mdi-speedometer',
               text: m.bitrate >= 1000 ? `${(m.bitrate / 1000).toFixed(1)} Mbps`
                                       : `${m.bitrate} kbps` })
  if (p?.container)
    out.push({ icon: 'mdi-file-document-outline', text: p.container.toUpperCase() })
  return out
})
</script>

<template>
  <div>
    <div v-if="info.length" class="media-chips">
      <v-chip v-for="c in info" :key="c.text" size="small" variant="tonal">
        <v-icon size="14" class="me-1">{{ c.icon }}</v-icon>{{ c.text }}
      </v-chip>
    </div>

    <template v-if="audios.length">
      <div class="stream-head">{{ t('detail.audio') }}</div>
      <div v-for="(a, i) in audios" :key="'a' + i" class="stream-row">
        <span class="stream-lang">{{ streamLang(a) }}</span>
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

    <template v-if="subs.length">
      <div class="stream-head">
        {{ t('detail.subtitles') }}
        <v-chip v-if="anySubCached()" size="x-small" color="success"
                variant="tonal" prepend-icon="mdi-check" class="ms-2">
          {{ t('detail.subsReady') }}
        </v-chip>
        <v-chip v-else-if="anySubPartial()" size="x-small" color="warning"
                variant="tonal" prepend-icon="mdi-alert-outline" class="ms-2">
          {{ t('detail.subsPartial') }}
        </v-chip>
        <v-spacer />
        <v-btn icon size="x-small" variant="text" :title="t('detail.subsReprocess')"
               :disabled="subsBusy" @click="$emit('reprocess')">
          <v-icon size="15" :class="{ spin: subsBusy }">mdi-refresh</v-icon>
        </v-btn>
      </div>
      <div v-for="(s, i) in subs" :key="'s' + i" class="stream-row">
        <span class="stream-lang">{{ streamLang(s) }}</span>
        <span class="stream-codec">{{ (s.codec || '').toUpperCase() }}</span>
        <span class="stream-title text-truncate">{{ s.title }}</span>
        <v-icon v-if="cachedSubs.has(String(s.id))" size="15" color="success"
                :title="t('detail.subsReady')">mdi-check-circle</v-icon>
        <v-icon v-else-if="partialSubs.has(String(s.id))" size="15" color="warning"
                :title="t('detail.subsPartial')">mdi-alert-outline</v-icon>
        <v-chip v-if="isPgs(s) && gsettings.pgsSubs" size="x-small" color="info"
                variant="tonal" :title="t('detail.subPgsBurn')">
          {{ t('play.subPgs') }}
        </v-chip>
        <v-chip v-if="subForced(s)" size="x-small" variant="outlined">
          {{ t('detail.forced') }}
        </v-chip>
        <v-chip v-if="s.selected" size="x-small" color="primary" variant="tonal">
          {{ t('detail.selected') }}
        </v-chip>
      </div>
    </template>

    <div v-if="!audios.length && !subs.length && !info.length"
         class="text-body-2 text-medium-emphasis mt-4">
      {{ t('detail.noStreams') }}
    </div>
  </div>
</template>

<style scoped>
.media-chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
.stream-head {
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: rgba(var(--v-theme-on-surface), 0.62);
  margin: 18px 0 6px;
  display: flex;
  align-items: center;
}
.stream-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 5px 8px;
  border-radius: 6px;
  font-size: 13px;
}
.stream-row:nth-child(odd) { background: rgba(var(--v-theme-on-surface), 0.04); }
.stream-lang { font-weight: 600; width: 84px; min-width: 84px; flex: none;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.stream-codec { color: rgba(var(--v-theme-on-surface), 0.62); width: 52px; flex: none; }
.stream-ch { color: rgba(var(--v-theme-on-surface), 0.62); width: 34px; flex: none; }
.stream-title { color: #c9c9c9; flex: 1; min-width: 0; }
.spin { animation: md-spin 1s linear infinite; }
@keyframes md-spin { to { transform: rotate(360deg); } }
</style>
