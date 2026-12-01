<script setup>
// Reparto con caras redondas, idéntico en todas las fichas (TMDB, Plex,
// darr): cada entrada {name|tag, role, thumb}; sin foto, silueta.
import { computed } from 'vue'

const props = defineProps({ cast: Array })
const list = computed(() => (props.cast || []).slice(0, 12)
  .map((c) => ({ name: c.name || c.tag || '', role: c.role || '',
                 thumb: c.thumb || '' }))
  .filter((c) => c.name))
</script>

<template>
  <div v-if="list.length" class="cast-row">
    <div v-for="c in list" :key="c.name" class="cast-person">
      <div class="cast-face">
        <img v-if="c.thumb" :src="c.thumb" loading="lazy" :alt="c.name" />
        <v-icon v-else size="26" color="#4d4d4d">mdi-account</v-icon>
      </div>
      <div class="cast-name text-truncate">{{ c.name }}</div>
      <div v-if="c.role" class="cast-role text-truncate">{{ c.role }}</div>
    </div>
  </div>
</template>

<style scoped>
.cast-row { display: grid; grid-template-columns: repeat(auto-fill, minmax(86px, 1fr)); gap: 14px 10px; }
.cast-person { min-width: 0; text-align: center; }
.cast-face {
  width: 72px; height: 72px; margin: 0 auto; border-radius: 50%;
  overflow: hidden; background: rgb(var(--v-theme-surface));
  display: flex; align-items: center; justify-content: center;
}
.cast-face img { width: 100%; height: 100%; object-fit: cover; display: block; }
.cast-name { margin-top: 6px; font-size: 12.5px; }
.cast-role { font-size: 11.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
</style>
