<script setup>
// Content origin badge: the source's face where we have one — a plugin
// source wears the icon the plugin itself ships (resolved through the plugin
// registry, never a brand hardcoded here), the core's own integrations their
// logo, the rest their mdi glyph on the brand color. In icon mode the parent
// must have position: relative (posters already have it).
import { computed } from 'vue'
import SourceIcon from './SourceIcon.vue'
import { sourceLogo } from '../lib/sources'
import { pluginIcon } from '../lib/plugins'

const P = {
  plex:        { icon: 'mdi-plex',               name: 'Plex',     bg: '#e5a00d', fg: '#241d05' },
  jellyfin:    { icon: 'mdi-jellyfish',          name: 'Jellyfin', bg: '#00a4dc', fg: '#04222e' },
  youtube:     { icon: 'mdi-youtube',            name: 'YouTube',  bg: '#ff0000', fg: '#fff' },
  dispatcharr: { icon: 'mdi-video-box',          name: 'VOD',      bg: '#00897b', fg: '#fff' },
  local:       { icon: 'mdi-harddisk',           name: 'Local',    bg: '#546e7a', fg: '#fff' },
  nfs:         { icon: 'mdi-server-network',     name: 'NFS',      bg: '#2e7d32', fg: '#fff' },
  cifs:        { icon: 'mdi-folder-network',     name: 'Samba',    bg: '#3949ab', fg: '#fff' },
  file:        { icon: 'mdi-file-video-outline', name: 'File',     bg: '#616161', fg: '#fff' },
  plugin:      { icon: 'mdi-puzzle-outline',     name: 'Plugin',   bg: '#7e57c2', fg: '#fff' },
  other:       { icon: 'mdi-help-circle-outline', name: '?',       bg: '#616161', fg: '#fff' },
}
const props = defineProps({
  provider: { type: String, default: 'other' },
  name: { type: String, default: '' },  // display name: tells plugin icons apart
  pluginId: { type: String, default: '' },  // plugin/provider id when the view has it
  text: Boolean, // full name (detail-page titles) instead of the icon
  label: String, // corner chip: this text rides as the tooltip
})
const p = computed(() => P[props.provider] || P.other)
const logo = computed(() => {
  if (props.provider === 'plugin') {
    const url = pluginIcon(props.pluginId, props.name)
    return url ? { img: url, alt: props.name, square: true } : null
  }
  return sourceLogo(props.provider)
})
</script>

<template>
  <!-- on detail pages, unknown origin: better not show junk -->
  <span v-if="text && !P[provider]" />
  <span v-else-if="text" class="prov-text"
        :style="{ background: p.bg, color: p.fg }">
    <!-- a square app-icon art rides its own colors (white silhouette only
         suits the monochrome marks) -->
    <SourceIcon v-if="logo" :source="provider" :name="name" :plugin-id="pluginId"
                :size="12" :class="logo.square ? '' : 'prov-text-logo'" />
    <v-icon v-else size="12">{{ p.icon }}</v-icon>{{ p.name }}
  </span>
  <!-- corner badge: the logo itself (a wordmark widens the chip), or the
       glyph on the brand color; the old text label survives as the tooltip.
       A square app-icon art IS the chip: no white plate around it. -->
  <span v-else class="prov"
        :class="{ 'prov-logo': logo && !logo.square, 'prov-square': logo?.square }"
        :title="label || p.name"
        :style="{ background: logo?.square ? 'transparent' : (logo ? '#fff' : p.bg),
                  color: p.fg }">
    <SourceIcon v-if="logo" :source="provider" :name="name" :plugin-id="pluginId"
                :size="logo.square ? 20 : 14" />
    <v-icon v-else size="13">{{ p.icon }}</v-icon>
  </span>
</template>

<style scoped>
.prov {
  position: absolute; top: 6px; left: 6px; z-index: 2;
  display: flex; align-items: center; justify-content: center;
  width: 20px; height: 20px; border-radius: 6px; line-height: 0;
  box-shadow: 0 1px 3px #00000070;
}
/* a logo chip hugs the art: tall enough to read, never eating the poster */
.prov-logo {
  width: auto; height: auto; padding: 3px 6px;
}
/* the square app-icon art is the chip itself: flush, its own rounding */
.prov-square { overflow: hidden; }
/* in em: the badge scales with the title size (hero h1, detail-page h5) */
.prov-text {
  display: inline-flex; align-items: center; gap: .35em;
  vertical-align: .12em; margin-right: .5em;
  font-size: .5em; font-weight: 700; letter-spacing: .4px;
  padding: .3em .65em; border-radius: .55em; line-height: 1.3;
  box-shadow: 0 1px 3px #00000070;
}
.prov-text :deep(.v-icon) { line-height: 0; }
/* on the brand-color chip the logo rides white: readable on any color */
.prov-text-logo { filter: brightness(0) invert(1); }
</style>
