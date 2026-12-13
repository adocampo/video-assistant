<script setup>
// Standard settings row: label on the left, control on the right (the star
// of the show), and below the description small and blue, with a box of
// the same color. All Settings options follow this pattern so the value
// never competes for space with the text.
defineProps({
  title: String,
  desc: String,
})
</script>

<template>
  <div class="set-row">
    <div class="set-info">
      <div class="text-body-1">{{ title }}</div>
      <div v-if="desc" class="set-desc">{{ desc }}</div>
    </div>
    <div class="set-ctl"><slot /></div>
  </div>
</template>

<style scoped>
.set-row {
  display: flex;
  align-items: center;
  gap: 20px;
  padding: 12px 0;
}
.set-row + .set-row { border-top: 1px solid rgba(var(--v-theme-on-surface), 0.07); }
.set-info { flex: 1; min-width: 0; }
.set-desc {
  display: inline-block;
  margin-top: 6px;
  font-size: 11.5px;
  line-height: 1.4;
  color: rgb(var(--v-theme-primary));
  background: rgba(var(--v-theme-primary), 0.07);
  border: 1px solid rgba(var(--v-theme-primary), 0.35);
  border-radius: 6px;
  padding: 3px 9px;
}
.set-ctl { flex: none; display: flex; align-items: center; gap: 8px; }
</style>
