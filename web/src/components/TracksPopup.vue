<script setup>
// The bar's tracks popup: audio and subtitle selectors over what's playing
// (it only gets here when the stream announces tracks) and «from the
// beginning» when there's a DVR window. Changing a track relaunches the SAME
// stream at the point we were: for the viewer the change is hot.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { switchTracks, startFromBeginning } from '../lib/players'
import { looksRaw, trackLabel } from '../lib/langs'

const props = defineProps({
  // { tracks, audio, subs, dvr, programStart } del reproductor que controla la barra
  info: { type: Object, required: true },
  // Web player en modo DRM: las pistas las lleva Shaka en el propio navegador
  // y se cambian en caliente (sin relanzar). Cuando existe `local`
  // ({ audio, subs, pick(kind, valor) }) el popup manda sobre él.
  local: { type: Object, default: null },
})
const { t } = useI18n()
const busy = ref(false)

const toast = (msg) => window.dispatchEvent(new CustomEvent('vass:toast', { detail: msg }))
// Display names: the stream's own label wins; a bare language code gets a
// human name (Spanish literals: data). «qaa»/«mul» are how RTVE labels the
// original version — meaningless for the user, so they read «V.O.». The wire
// values (index/lang) travel untouched.
const LANG_ES = { es: 'Español', spa: 'Español', ca: 'Català', cat: 'Català',
                  gl: 'Galego', glg: 'Galego', eu: 'Euskera', eus: 'Euskera',
                  en: 'Inglés', eng: 'Inglés', fr: 'Francés', fra: 'Francés',
                  de: 'Alemán', deu: 'Alemán', it: 'Italiano', ita: 'Italiano',
                  pt: 'Portugués', por: 'Portugués', qaa: 'V.O.', mul: 'V.O.' }
const trackName = (x) => {
  // a tidy label stays the service's own; a raw code goes through the
  // house's language names (the qaa/mul → V.O. special case rides first)
  if (x.name && !looksRaw(x.name)) return x.name
  return LANG_ES[String(x.lang || '').toLowerCase()]
    || trackLabel(x.name, x.lang) || x.lang
    || t('play.audioN', { n: x.index + 1 })
}
// En modo local (DRM) siempre hay una pista de audio activa: no hay «por
// defecto» que elegir, la lista es la lista.
const audioItems = computed(() => [
  ...(props.local ? [] : [{ title: t('play.default'), value: '' }]),
  ...(props.info.tracks?.audio || []).map((a) => ({ title: trackName(a), value: String(a.index) })),
])
const subItems = computed(() => [
  ...(props.local ? [] : [{ title: t('play.default'), value: '' }]),
  { title: t('play.noSubs'), value: 'none' },
  ...(props.info.tracks?.subs || []).map((s) => ({ title: trackName(s), value: String(s.index) })),
])
const audioVal = computed(() => props.local
  ? String(props.local.audio ?? '') : (props.info.audio || ''))
const subsVal = computed(() => props.local
  ? String(props.local.subs ?? 'none') : (props.info.subs || ''))
const hasAudio = computed(() => (props.info.tracks?.audio || []).length > 0)
const hasSubs = computed(() => (props.info.tracks?.subs || []).length > 0)
const canRestart = computed(() => (props.info.dvr || 0) > 0 || !!props.info.programStart)

async function run(fn) {
  if (busy.value) return
  busy.value = true
  try {
    await fn()
  } catch (e) {
    toast(t('play.sendFailed', { error: e.message || String(e) }))
  } finally {
    busy.value = false
  }
}
function pickAudio(v) {
  if (String(v ?? '') === audioVal.value) return
  if (props.local) { run(async () => props.local.pick('audio', String(v))); return }
  run(() => switchTracks(String(v), props.info.subs || ''))
}
function pickSubs(v) {
  if (String(v ?? '') === subsVal.value) return
  if (props.local) { run(async () => props.local.pick('subs', String(v))); return }
  run(() => switchTracks(props.info.audio || '', String(v)))
}
</script>

<template>
  <div class="tracks-pop pa-3" style="min-width: 250px; max-width: 320px">
    <div class="text-caption text-medium-emphasis">{{ t('play.audioTrack') }}</div>
    <v-select v-if="hasAudio" density="compact" variant="outlined" hide-details
              class="mt-1" :disabled="busy"
              :model-value="audioVal" :items="audioItems" item-title="title"
              item-value="value" @update:model-value="pickAudio" />
    <div v-else class="text-body-2 text-medium-emphasis mt-1">—</div>
    <div class="text-caption text-medium-emphasis mt-3">{{ t('play.subTrack') }}</div>
    <v-select v-if="hasSubs" density="compact" variant="outlined" hide-details
              class="mt-1" :disabled="busy"
              :model-value="subsVal" :items="subItems" item-title="title"
              item-value="value" @update:model-value="pickSubs" />
    <div v-else class="text-body-2 text-medium-emphasis mt-1">—</div>
    <v-btn v-if="canRestart" block variant="text" class="mt-3 text-none"
           prepend-icon="mdi-restart" :loading="busy"
           :title="t('play.startFromBeginning')" @click="run(startFromBeginning)">
      {{ info.programStart ? t('play.startFromBeginning') : t('play.fromDvrStart') }}
    </v-btn>
    <div v-if="busy" class="text-caption text-medium-emphasis mt-2">
      {{ t('play.trackSwitching') }}
    </div>
  </div>
</template>
