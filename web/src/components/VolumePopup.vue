<script setup>
// Bar volume popup. Without a group: one slider for the controlled player.
// With a group (MA-style): one slider per member plus a global one that sets
// everyone's level. The Web member drives the <video> live; the external ones
// travel to HA on slider release (not on every pixel).
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { webPlayer, setVolume, toggleMute } from '../lib/webplayer'
import { setVolOn } from '../lib/players'

const props = defineProps({
  // [{ id, name, web, entry }] — entry = the member's now_playing entry
  members: { type: Array, default: () => [] },
  playerName: String,
})
const { t } = useI18n()

const grouped = computed(() => props.members.length > 1)
const volOf = (m) => m.web
  ? (webPlayer.muted ? 0 : webPlayer.volume)
  : (m.entry?.volume ?? null)
const canOf = (m) => m.web || !!m.entry?.supports_volume

// local sliders: while dragging, the now_playing polling must not stomp on
// them; on release they travel to HA (external) or to the <video> (web, live)
const slide = ref({})
const global = ref(0)
const dragging = ref(false)
const volsKey = computed(() =>
  props.members.map((m) => `${m.id}:${Math.round((volOf(m) ?? -1) * 100)}`).join(','))
watch(volsKey, () => {
  if (dragging.value) return
  const s = {}
  for (const m of props.members) s[m.id] = volOf(m) ?? 0
  slide.value = s
  const vs = props.members.map(volOf).filter((v) => v != null)
  global.value = vs.length ? vs.reduce((a, b) => a + b, 0) / vs.length : 0
}, { immediate: true })

function onSlide(m, v) {
  const x = Array.isArray(v) ? v[0] : v
  slide.value = { ...slide.value, [m.id]: x }
  if (m.web) setVolume(x)   // the <video> handles every pixel
}
function onSlideEnd(m) {
  dragging.value = false
  if (!m.web && m.entry?.supports_volume) setVolOn(m.id, slide.value[m.id], true)
}
function onGlobal(v) {
  const x = Array.isArray(v) ? v[0] : v
  global.value = x
  // the global sets the same level on everyone (proportional: each device
  // maps it to its own scale); the Web is heard already while dragging
  const s = {}
  for (const m of props.members) {
    s[m.id] = x
    if (m.web) setVolume(x)
  }
  slide.value = s
}
function onGlobalEnd() {
  dragging.value = false
  for (const m of props.members) {
    if (!m.web && m.entry?.supports_volume) setVolOn(m.id, global.value, true)
  }
}
const pct = (v) => (v == null ? '—' : Math.round(v * 100))
const iconOf = (m) => {
  const v = volOf(m)
  return !v ? 'mdi-volume-off' : 'mdi-volume-high'
}
const anyWeb = computed(() => props.members.some((m) => m.web))
</script>

<template>
  <v-card variant="flat" color="#262626" width="380" class="vass-popup">
    <div class="vol-handle" />
    <div class="px-5 pb-5 pt-1">
      <div class="text-h6">{{ t('play.volume') }}</div>
      <div class="vol-sub">
        {{ playerName }}<template v-if="grouped"> +{{ members.length - 1 }}</template>
      </div>
      <v-divider class="my-3" />

      <div v-for="m in members" :key="m.id" class="vol-row">
        <div class="vol-name text-truncate">
          <v-icon size="14">{{ m.web ? 'mdi-web' : 'mdi-television' }}</v-icon>
          {{ m.name }}
        </div>
        <div class="d-flex align-center" style="gap: 12px">
          <v-btn icon variant="text" :disabled="!m.web" @click="toggleMute">
            <v-icon size="22">{{ iconOf(m) }}</v-icon>
          </v-btn>
          <v-slider hide-details class="flex-grow-1" color="primary" :min="0" :max="1" :step="0.05"
                    :model-value="slide[m.id] ?? 0" :disabled="!canOf(m)"
                    @start="dragging = true" @update:model-value="(v) => onSlide(m, v)"
                    @end="onSlideEnd(m)" />
          <span class="vol-pct">{{ pct(volOf(m)) }}</span>
        </div>
      </div>

      <template v-if="grouped">
        <v-divider class="my-2" />
        <div class="vol-name dim">{{ t('play.groupVolume') }}</div>
        <div class="d-flex align-center" style="gap: 12px">
          <v-btn icon variant="text" :disabled="!anyWeb" @click="toggleMute">
            <v-icon size="22">mdi-volume-high</v-icon>
          </v-btn>
          <v-slider hide-details class="flex-grow-1" :min="0" :max="1" :step="0.05"
                    v-model="global" color="primary"
                    @start="dragging = true" @update:model-value="onGlobal" @end="onGlobalEnd" />
          <span class="vol-pct">{{ pct(global) }}</span>
        </div>
      </template>

      <div v-if="!members.some((m) => canOf(m))" class="vol-sub mt-2">
        {{ t('play.volOnDevice') }}
      </div>
    </div>
  </v-card>
</template>

<style scoped>
.vol-handle {
  width: 40px;
  height: 4px;
  border-radius: 2px;
  background: rgba(255, 255, 255, 0.25);
  margin: 10px auto 14px;
}
.vol-sub { font-size: 13px; color: #a0a0a0; }
.vol-pct { font-size: 13px; color: #d8d8d8; min-width: 28px; text-align: right; }
.vol-name {
  font-size: 12px; color: #b8b8b8; padding: 6px 2px 0;
  display: flex; align-items: center; gap: 6px;
}
.vol-name.dim { color: #9a9a9a; }
.vol-row + .vol-row { margin-top: 2px; }
</style>
