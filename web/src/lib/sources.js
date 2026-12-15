// One identity per source, shared by every badge, list and legend: the brand
// logo when we ship one (Dispatcharr, RTVE Play), a sober mdi glyph for the
// rest. The corner badges, the source settings and the TV legends all read
// from here, so a source never wears two different faces.
// The owner wants SQUARE icons for plugins: the wide RTVE wordmark read badly
// in the sidebar and the badges, so rtve-play.png is the official square app
// icon (the Google Play URL only answers with a browser UA; the wordmark is
// gone). `square` tells the renderers to ride the art as-is: a full-color
// square can't ride the white silhouette filter the monochrome marks use.
import dispatcharrLogo from '../assets/brand/dispatcharr.png'
import rtveLogo from '../assets/brand/rtve-play.png'

// The plugin logos we know by name: a plugin called «RTVE Play» wears the
// RTVE square (matched loosely: the display name is the plugin's own).
const PLUGIN_LOGOS = [
  { test: (name) => /rtve/i.test(name), img: rtveLogo, alt: 'RTVE Play',
    square: true },
]

/** The brand logo of a source, or null when it rides on a glyph. */
export function sourceLogo(source, name = '') {
  if (source === 'dispatcharr') return { img: dispatcharrLogo, alt: 'Dispatcharr' }
  if (source === 'plugin') return PLUGIN_LOGOS.find((l) => l.test(name || '')) || null
  return null
}

/** The mdi glyph of a source (used when there's no logo, and as its color). */
export function sourceGlyph(source) {
  return {
    plex: { icon: 'mdi-plex', color: '#e5a00d' },
    jellyfin: { icon: 'mdi-jellyfish', color: '#00a4dc' },
    youtube: { icon: 'mdi-youtube', color: '#ff0000' },
    dispatcharr: { icon: 'mdi-television-classic', color: '#ff7043' },
    local: { icon: 'mdi-harddisk', color: '#90a4ae' },
    nfs: { icon: 'mdi-nas', color: '#66bb6a' },
    cifs: { icon: 'mdi-folder-network', color: '#ab47bc' },
    file: { icon: 'mdi-file-video-outline', color: '#9e9e9e' },
    plugin: { icon: 'mdi-puzzle-outline', color: '#7e57c2' },
  }[source] || { icon: 'mdi-help-circle-outline', color: '#757575' }
}
