<script setup>
// Content origin badge: icon for posters, full name for detail pages.
// Brand colors: told apart at a glance. In icon mode the parent must have
// position: relative (posters already have it).
import { computed } from 'vue'

const P = {
  plex:        { icon: 'mdi-plex',               name: 'Plex',     bg: '#e5a00d', fg: '#241d05' },
  jellyfin:    { icon: 'mdi-jellyfish',          name: 'Jellyfin', bg: '#00a4dc', fg: '#04222e' },
  youtube:     { icon: 'mdi-youtube',            name: 'YouTube',  bg: '#ff0000', fg: '#fff' },
  dispatcharr: { icon: 'mdi-video-box',         name: 'VOD',      bg: '#00897b', fg: '#fff' },
  local:       { icon: 'mdi-harddisk',           name: 'Local',    bg: '#546e7a', fg: '#fff' },
  nfs:         { icon: 'mdi-server-network',     name: 'NFS',      bg: '#2e7d32', fg: '#fff' },
  cifs:        { icon: 'mdi-folder-network',     name: 'Samba',    bg: '#3949ab', fg: '#fff' },
  file:        { icon: 'mdi-file-video-outline', name: 'File',     bg: '#616161', fg: '#fff' },
  plugin:      { icon: 'mdi-puzzle-outline',     name: 'Plugin',   bg: '#7e57c2', fg: '#fff' },
  other:       { icon: 'mdi-help-circle-outline', name: '?',       bg: '#616161', fg: '#fff' },
}
const props = defineProps({
  provider: { type: String, default: 'other' },
  text: Boolean, // full name (detail-page titles) instead of the icon
  label: String, // corner chip with this text instead of the bare icon
})
const p = computed(() => P[props.provider] || P.other)
</script>

<template>
  <!-- on detail pages, unknown origin: better not show junk -->
  <span v-if="text && !P[provider]" />
  <span v-else-if="text" class="prov-text"
        :style="{ background: p.bg, color: p.fg }">
    <v-icon size="12">{{ p.icon }}</v-icon>{{ p.name }}
  </span>
  <span v-else-if="label" class="prov prov-chip" :title="label"
        :style="{ background: p.bg, color: p.fg }">{{ label }}</span>
  <span v-else class="prov" :title="p.name"
        :style="{ background: p.bg, color: p.fg }">
    <v-icon size="13">{{ p.icon }}</v-icon>
  </span>
</template>

<style scoped>
.prov {
  position: absolute; top: 6px; left: 6px; z-index: 2;
  display: flex; align-items: center; justify-content: center;
  width: 20px; height: 20px; border-radius: 6px; line-height: 0;
  box-shadow: 0 1px 3px #00000070;
}
/* corner text chip (Discover rows): small enough to never eat the poster */
.prov-chip {
  width: auto; height: auto; padding: 2px 7px; line-height: 1.4;
  font-size: 10px; font-weight: 700; letter-spacing: .3px;
  max-width: calc(100% - 12px);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
/* in em: the badge scales with the title size (hero h1, detail-page h5) */
.prov-text {
  display: inline-flex; align-items: center; gap: .35em;
  vertical-align: .12em; margin-right: .5em;
  font-size: .5em; font-weight: 700; letter-spacing: .4px;
  padding: .3em .65em; border-radius: .55em; line-height: 1.3;
  box-shadow: 0 1px 3px #00000070;
}
.prov-text :deep(.v-icon) { line-height: 0; }
</style>
