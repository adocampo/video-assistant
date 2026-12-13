<script setup>
// "More like this" of the detail pages: grid of TMDB posters. Each row
// {tmdb_id, title, year, poster, owned?}; the click is decided by the caller
// (each detail page knows where its recommendations go).
defineProps({ items: { type: Array, default: () => [] },
             ownedLabel: { type: String, default: '' } })
const emit = defineEmits(['open'])
</script>

<template>
  <div v-if="items.length" class="rec-grid">
    <div v-for="r in items" :key="r.tmdb_id" class="rec-card" @click="emit('open', r)">
      <div class="rec-img" :class="{ owned: r.owned }">
        <img :src="r.poster" loading="lazy" :alt="r.title" />
        <div v-if="r.owned" class="rec-owned">
          <v-icon size="13">mdi-check-circle</v-icon>
          <span>{{ ownedLabel }}</span>
        </div>
      </div>
      <div class="rec-title text-truncate">{{ r.title }}</div>
      <div class="rec-year">{{ r.year || '' }}</div>
    </div>
  </div>
</template>

<style scoped>
.rec-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(150px, 46vw), 1fr));
  gap: 18px 14px; margin-top: 14px;
}
.rec-card { cursor: pointer; min-width: 0; }
.rec-img {
  position: relative;
  aspect-ratio: 2 / 3; border-radius: 8px; overflow: hidden;
  background: rgb(var(--v-theme-surface)); transition: transform 0.15s, box-shadow 0.15s;
}
.rec-img.owned { outline: 2px solid #4caf50; outline-offset: -2px; }
.rec-owned {
  position: absolute; left: 0; right: 0; bottom: 0; z-index: 2;
  display: flex; align-items: center; gap: 4px;
  padding: 3px 6px; font-size: 11px; font-weight: 600; color: #fff;
  background: rgba(46, 125, 50, 0.92);
}
.rec-card:hover .rec-img {
  transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0, 0, 0, 0.5);
}
.rec-img img { width: 100%; height: 100%; object-fit: cover; display: block; }
.rec-title { margin-top: 8px; font-size: 13.5px; }
.rec-year { font-size: 12px; color: rgba(var(--v-theme-on-surface), 0.62); }
</style>
