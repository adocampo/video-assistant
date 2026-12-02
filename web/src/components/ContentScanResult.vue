<script setup>
import { useI18n } from 'vue-i18n'

// Resultado de vass/contentscan: veredicto (series/pelis/mixto), recuentos,
// ejemplos y la pista de a qué librería conviene mandarlo.
const { t, n } = useI18n()
defineProps({ res: { type: Object, required: true } })

const V = {
  shows: { icon: 'mdi-television-classic', color: '#42a5f5' },
  movies: { icon: 'mdi-filmstrip', color: '#e5a00d' },
  mixed: { icon: 'mdi-layers-outline', color: '#ab47bc' },
  empty: { icon: 'mdi-help-circle-outline', color: '#9e9e9e' },
}
</script>

<template>
  <div>
    <div class="d-flex align-center" style="gap: 10px">
      <v-icon :color="V[res.verdict].color" size="22">{{ V[res.verdict].icon }}</v-icon>
      <span class="text-subtitle-1">{{ t(`contentScan.v_${res.verdict}`) }}</span>
    </div>
    <div class="text-body-2 mt-1">
      <template v-if="res.shows.n || res.movies.n">
        <span v-if="res.shows.n">{{ n('contentScan.showsN', { count: res.shows.n }) }}</span>
        <span v-if="res.shows.n && res.movies.n"> · </span>
        <span v-if="res.movies.n">{{ n('contentScan.moviesN', { count: res.movies.n }) }}</span>
      </template>
      <template v-else>{{ t('contentScan.noVideos') }}</template>
    </div>
    <div v-if="res.shows.samples.length" class="mt-2">
      <v-chip v-for="s in res.shows.samples" :key="s" size="x-small"
              variant="tonal" class="ma-1">{{ s }}</v-chip>
    </div>
    <div v-if="res.movies.samples.length" class="mt-1">
      <v-chip v-for="m in res.movies.samples" :key="m" size="x-small"
              variant="tonal" class="ma-1">{{ m }}</v-chip>
    </div>
    <div class="text-caption text-medium-emphasis mt-3">
      {{ t(`contentScan.hint_${res.verdict}`) }}
      <template v-if="res.truncated"> · {{ t('contentScan.truncated') }}</template>
    </div>
  </div>
</template>
