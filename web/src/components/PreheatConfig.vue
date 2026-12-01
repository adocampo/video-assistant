<script setup>
import { useI18n } from 'vue-i18n'

// Bloque de configuración de precalentado de subtítulos, compartido por
// fuentes de ficheros y librerías Plex. El padre es dueño del objeto cfg
// (se muta en directo); basta con leerlo al guardar.
const props = defineProps({ cfg: Object })
const { t } = useI18n()

const MODES = ['new', 'all']
const SCHEDULES = ['night', 'always']
const LANGS = ['es', 'en', 'fr', 'de', 'it', 'pt', 'ja']
</script>

<template>
  <div>
    <div class="d-flex align-center" style="gap: 10px">
      <v-icon size="20" color="primary">mdi-subtitles</v-icon>
      <span class="text-subtitle-1">{{ t('preheat.title') }}</span>
      <v-spacer />
      <v-switch v-model="props.cfg.enabled" hide-details density="compact" inset
                :label="t('preheat.enabled')" />
    </div>
    <div class="ph-desc mb-2">{{ t('preheat.desc') }}</div>
    <template v-if="props.cfg.enabled">
      <div class="d-flex flex-wrap ga-4 align-start">
        <v-select v-model="props.cfg.mode" :label="t('preheat.mode')"
                  variant="outlined" density="compact" hide-details
                  style="max-width: 220px"
                  :items="MODES.map((m) => ({ title: t(`preheat.mode_${m}`), value: m }))" />
        <v-select v-model="props.cfg.schedule" :label="t('preheat.schedule')"
                  variant="outlined" density="compact" hide-details
                  style="max-width: 190px"
                  :items="SCHEDULES.map((s) => ({ title: t(`preheat.sched_${s}`), value: s }))" />
        <template v-if="props.cfg.schedule === 'night'">
          <v-text-field v-model="props.cfg.start" :label="t('preheat.start')"
                        type="time" variant="outlined" density="compact"
                        hide-details style="max-width: 130px" />
          <v-text-field v-model="props.cfg.end" :label="t('preheat.end')"
                        type="time" variant="outlined" density="compact"
                        hide-details style="max-width: 130px" />
        </template>
        <v-select v-model="props.cfg.lang" :label="t('preheat.lang')"
                  variant="outlined" density="compact" hide-details
                  style="max-width: 110px"
                  :items="LANGS.map((l) => ({ title: l.toUpperCase(), value: l }))" />
        <v-text-field v-model.number="props.cfg.prio" :label="t('preheat.prio')"
                      type="number" variant="outlined" density="compact"
                      hide-details style="max-width: 90px" />
      </div>
      <div class="ph-desc mt-3">{{ t('preheat.modeHint') }}</div>
    </template>
  </div>
</template>

<style scoped>
.ph-desc {
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.62);
  line-height: 1.4;
}
</style>
