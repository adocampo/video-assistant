// One identity per source, shared by every badge, list and legend: the logo
// of the core's OWN integrations (Dispatcharr), a sober mdi glyph for the
// rest. Plugin brands are NOT here — a plugin wears the icon the plugin
// itself ships inside its package, served by GET /api/plugins/{id}/icon and
// resolved through lib/pluginIcons.js. The core hardcodes no plugin brand.
// `square` tells the renderers to ride the art as-is: a full-color app-icon
// square can't ride the white silhouette filter the monochrome marks use.
import dispatcharrLogo from '../assets/brand/dispatcharr.png'

/** The core's own brand logo for a source, or null when it rides on a glyph. */
export function sourceLogo(source) {
  if (source === 'dispatcharr') return { img: dispatcharrLogo, alt: 'Dispatcharr' }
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
