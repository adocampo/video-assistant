<script setup>
// The face of a source: its brand logo when we ship one (Dispatcharr,
// RTVE Play), a sober mdi glyph for the rest (Plex's own mark, a hard disk
// for local files…). `name` is the source's display name: it tells the
// plugin logos apart (the «RTVE Play» plugin wears the RTVE square).
// Logos keep their own colors; glyphs carry the source's brand color.
import { computed } from 'vue'
import { sourceGlyph, sourceLogo } from '../lib/sources'

const props = defineProps({
  source: { type: String, default: 'other' },   // plex | local | nfs | cifs | dispatcharr | plugin | …
  name: { type: String, default: '' },          // display name (plugin logos)
  size: { type: [Number, String], default: 16 },
})
const logo = computed(() => sourceLogo(props.source, props.name))
const glyph = computed(() => sourceGlyph(props.source))
const px = computed(() => `${Number.parseInt(props.size, 10) || 16}px`)
</script>

<template>
  <img v-if="logo" :src="logo.img" :alt="logo.alt" :title="logo.alt"
       class="src-logo" :class="{ square: logo.square }"
       :style="{ height: px }" />
  <v-icon v-else :size="size" :color="glyph.color">{{ glyph.icon }}</v-icon>
</template>

<style scoped>
.src-logo {
  display: block; width: auto; object-fit: contain;
  filter: drop-shadow(0 1px 2px #00000066);
}
/* app-icon art: keeps its own colors, so it carries a slight rounding */
.src-logo.square { border-radius: 0.25em; }
</style>
