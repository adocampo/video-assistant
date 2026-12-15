<script setup>
// The face of a source. A plugin source wears the icon the plugin itself
// ships in its package (GET /api/plugins/{id}/icon — the core hardcodes no
// plugin brand); the core's own integrations wear the logo we ship for them
// (Dispatcharr); everything else rides a sober mdi glyph (Plex's own mark,
// a hard disk for local files…). `plugin-id` is the exact handle when the
// view has one (a plugin id or one of its provider ids); `name` is the
// display name, enough to tell the plugin apart when it doesn't. A source
// that resolves to no art falls back to the neutral glyph — even when its
// icon URL dies. Logos keep their own colors; glyphs carry the brand color.
import { computed, ref } from 'vue'
import { sourceGlyph, sourceLogo } from '../lib/sources'
import { pluginIcon } from '../lib/plugins'

const props = defineProps({
  source: { type: String, default: 'other' },   // plex | local | nfs | cifs | dispatcharr | plugin | …
  name: { type: String, default: '' },          // display name (alt/title, plugin lookup)
  pluginId: { type: String, default: '' },      // plugin or provider id (exact lookup)
  size: { type: [Number, String], default: 16 },
})
const pluginArt = computed(() => {
  if (props.source !== 'plugin') return null
  const url = pluginIcon(props.pluginId, props.name)
  return url ? { img: url, alt: props.name, square: true } : null
})
const broken = ref(false)   // a dead icon URL: the glyph takes over
const logo = computed(() =>
  broken.value ? null : (pluginArt.value || sourceLogo(props.source)))
const glyph = computed(() => sourceGlyph(props.source))
const px = computed(() => `${Number.parseInt(props.size, 10) || 16}px`)
</script>

<template>
  <img v-if="logo" :src="logo.img" :alt="logo.alt" :title="logo.alt"
       class="src-logo" :class="{ square: logo.square }"
       :style="{ height: px }" @error="broken = true" />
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
