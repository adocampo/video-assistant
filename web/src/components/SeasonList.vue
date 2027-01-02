<script setup>
// The season list every series ficha wears (owner, 19-dic: no flat episode
// dump — one row per season, and clicking a season expands its episodes
// right here). The Plex series taught the layout (cover, title, sub line,
// expansion); plugin cards now wear the same one, fed by lib/seasons. The
// shell decides nothing about sources: rows arrive normalized, clicks come
// back out (toggle = expand/collapse, open = the season's own page when the
// source has one, episode = whoever owns that row opens it).
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'

defineProps({
  // [{ key, n, title, sub, summary, poster, missing, open }]
  seasons: { type: Array, default: () => [] },
  // season key → [{ key, num, title, thumb, meta, summary, seen, pct }]
  epsOf: { type: Object, default: () => ({}) },
  epsBusy: { type: String, default: '' },   // the season whose page is coming
  // the series' own art (poster → backdrop, resolved by the caller): a
  // season without its own poster wears it instead of the empty frame
  // (owner, 20-dic — no white holes, no TV placeholder while art exists)
  fallback: { type: String, default: '' },
})
const emit = defineEmits(['toggle', 'open', 'episode'])
const { t } = useI18n()

// a cover or a still that 404s falls to its icon and stays fallen (the
// shell does the same with the hero poster)
const broken = ref(new Set())
const fell = (k) => { if (!broken.value.has(k)) broken.value = new Set([...broken.value, k]) }
</script>

<template>
  <div class="seasons">
    <template v-for="s in seasons" :key="s.key">
      <div class="season-row" :class="{ open: s.open, missing: s.missing }">
        <div class="season-cover" :class="{ 'missing-cover': s.missing }"
             :title="s.missing ? '' : t('series.viewSeason')"
             @click.stop="!s.missing && emit('open', s)">
          <img v-if="(s.poster || fallback) && !broken.has('s' + s.key)"
               :src="s.poster || fallback"
               loading="lazy" :alt="s.title" @error="fell('s' + s.key)" />
          <div v-else class="poster-fallback"><v-icon size="22">mdi-television-classic</v-icon></div>
        </div>
        <div class="season-main" @click="emit('toggle', s)">
          <div class="season-title">
            {{ s.title }}
            <span v-if="s.missing" class="missing-badge">
              <v-icon size="12">mdi-book-alert-outline</v-icon>
              {{ t('series.missingBadge') }}
            </span>
          </div>
          <div v-if="s.sub" class="season-sub">{{ s.sub }}</div>
          <div v-if="s.summary" class="season-overview">{{ s.summary }}</div>
        </div>
        <slot name="season-extra" :season="s" />
        <v-icon size="16" class="season-go" @click="emit('toggle', s)">
          {{ s.open ? 'mdi-chevron-up' : 'mdi-chevron-down' }}
        </v-icon>
      </div>
      <div v-if="s.open" class="season-eps">
        <v-progress-linear v-if="epsBusy === s.key" indeterminate color="primary" />
        <div v-for="e in epsOf[s.key] || []" :key="e.key" class="ep-row"
             :class="{ 'ep-missing': e.missing }"
             @click="emit('episode', e, s)">
          <div class="ep-still">
            <img v-if="e.thumb && !broken.has('e' + e.key)" :src="e.thumb"
                 loading="lazy" :alt="e.title" @error="fell('e' + e.key)" />
            <div v-else class="poster-fallback">
              <v-icon size="20">mdi-play-box-outline</v-icon>
            </div>
            <!-- the watch marks only exist when the caller knows them:
                 null paints nothing, a source never guesses a viewer -->
            <span v-if="e.seen === false && !e.pct" class="ep-unseen"
                  :title="t('series.unwatched')" />
            <!-- an episode the shelf lacks: lila while Seerr is fetching it,
                 rojo otherwise (owner, 2-ene) -->
            <span v-if="e.missing" class="ep-want"
                  :class="e.want === 'downloading' ? 'want-dl' : 'want-absent'"
                  :title="t(e.want === 'downloading' ? 'series.epDownloading'
                            : 'series.epAbsent')" />
            <div v-if="e.pct" class="watch-progress">
              <div :style="{ width: e.pct + '%' }" />
            </div>
            <v-icon v-if="e.seen" size="16" class="ep-seen"
                    color="success" fill="currentColor">mdi-check-circle</v-icon>
            <slot name="episode-still" :episode="e" :season="s" />
          </div>
          <div class="ep-main">
            <div class="ep-title">
              <span v-if="e.num" class="ep-num">{{ e.num }}</span>
              <span class="text-truncate">{{ e.title }}</span>
            </div>
            <div v-if="e.meta" class="ep-meta">{{ e.meta }}</div>
            <div v-if="e.summary" class="ep-summary">{{ e.summary }}</div>
          </div>
          <slot name="episode-extra" :episode="e" :season="s" />
        </div>
        <div v-if="!epsBusy && !(epsOf[s.key] || []).length"
             class="text-caption text-medium-emphasis pa-2">
          {{ t('browse.empty') }}
        </div>
        <slot name="season-foot" :season="s" />
      </div>
    </template>
  </div>
</template>

<style scoped>
.season-row {
  display: flex; align-items: center; gap: 14px;
  padding: 8px; border-radius: 8px; cursor: pointer;
}
.season-row:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
.season-row.open { background: rgba(var(--v-theme-on-surface), 0.09); }
.season-cover {
  width: 56px; height: 84px; flex: none;
  border-radius: 6px; overflow: hidden; background: rgb(var(--v-theme-surface));
  cursor: pointer;
}
.season-cover:hover { outline: 2px solid #03a9f4; outline-offset: -2px; }
.season-cover img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-fallback {
  width: 100%; height: 100%;
  display: flex; align-items: center; justify-content: center;
  color: #4d4d4d;
}
.season-main { flex: 1; min-width: 0; }
.season-title { font-size: 14.5px; }
.season-sub { font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.season-go { opacity: 0.7; }
.season-go:hover { opacity: 1; color: #03a9f4; }
.season-overview {
  font-size: 12px; color: #8f8f8f; margin-top: 2px;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}

/* a season you don't have yet: at a glance — red border, badge, dimmed art;
   it expands with its preview episodes but nobody plays them */
.season-row.missing { border-left: 3px solid rgba(229, 57, 53, 0.7); }
.season-cover.missing-cover { outline: 2px solid #e53935; outline-offset: -2px; }
.season-cover.missing-cover:hover { outline-color: #ef5350; }
.season-cover.missing-cover img { filter: grayscale(0.6) opacity(0.8); }
.missing-badge {
  display: inline-flex; align-items: center; gap: 4px;
  margin-left: 8px; vertical-align: 2px;
  font-size: 11px; font-weight: 600; color: #ff8a80;
  background: rgba(229, 57, 53, 0.16); border: 1px solid rgba(229, 57, 53, 0.5);
  border-radius: 6px; padding: 1px 7px;
}

/* the expanded episodes, aligned after the cover */
.season-eps { padding: 4px 0 8px 70px; }
.ep-row {
  display: flex; gap: 16px; align-items: flex-start;
  padding: 8px; border-radius: 10px; cursor: pointer;
}
.ep-row:hover { background: rgba(var(--v-theme-on-surface), 0.07); }
/* an episode the shelf lacks: dimmed, unplayable, and dotted by state
   (lila en descarga, rojo no la tienes) — owner, 2-ene */
.ep-row.ep-missing { cursor: default; }
.ep-row.ep-missing:hover { background: transparent; }
.ep-row.ep-missing .ep-still img { filter: grayscale(0.75) opacity(0.45); }
.ep-want {
  position: absolute; top: 6px; right: 6px;
  width: 8px; height: 8px; border-radius: 50%;
}
.ep-want.want-dl { background: #ab47bc; box-shadow: 0 0 6px rgba(171, 71, 188, 0.8); }
.ep-want.want-absent { background: #e53935; box-shadow: 0 0 6px rgba(229, 57, 53, 0.8); }
.ep-still {
  position: relative; flex: none;
  width: 156px; aspect-ratio: 16 / 9;
  border-radius: 8px; overflow: hidden; background: rgb(var(--v-theme-surface));
}
.ep-still img { width: 100%; height: 100%; object-fit: cover; display: block; }
.ep-unseen {
  position: absolute; top: 6px; right: 6px;
  width: 8px; height: 8px; border-radius: 50%;
  background: #03a9f4; box-shadow: 0 0 6px rgba(3, 169, 244, 0.8);
}
.ep-seen { position: absolute; top: 4px; right: 4px; filter: drop-shadow(0 1px 3px #000); }
.watch-progress {
  position: absolute; left: 0; right: 0; bottom: 0; height: 4px;
  background: #ffffff40;
}
.watch-progress > div { height: 100%; background: #03a9f4; }
.ep-main { flex: 1; min-width: 0; }
.ep-title { display: flex; align-items: baseline; gap: 8px; font-size: 14.5px; min-width: 0; }
.ep-num { color: rgba(var(--v-theme-on-surface), 0.62); font-variant-numeric: tabular-nums; flex: none; }
.ep-meta { margin-top: 2px; font-size: 12.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
.ep-summary {
  margin-top: 4px; font-size: 13px; color: #b8b8b8; line-height: 1.45;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
  overflow: hidden;
}

@media (max-width: 700px) {
  .season-eps { padding-left: 8px; }
  .ep-still { width: 110px; }
  .ep-summary { display: none; }
  /* season row on a phone: the text takes the whole first line next to
     the cover, and the extras (request, eye, chevron) drop below —
     one line can't carry title + «Request» + eye + chevron (owner, 2-ene:
     «colocarías el texto arriba y los botones por debajo») */
  .season-row { flex-wrap: wrap; }
  .season-main { flex: 1 1 calc(100% - 70px); }
}
</style>
