<script setup>
// Hoja «Reproductores» de la barra: lista con el estado de cada uno y cambio
// de destino. Vive dentro de los v-menus anclados al icono del reproductor.
import { useI18n } from 'vue-i18n'
import { players, nowPlaying, stopOn, switchTo, playCtx, pauseOn, resumeOn } from '../lib/players'
import { webPlayer, togglePlay } from '../lib/webplayer'

const emit = defineEmits(['close'])
const { t } = useI18n()

function isPausedOn(p) {
  return !!nowPlaying.value.find((x) => x.id === p.id && x.paused)
}
function isActiveOn(p) {
  return p.kind === 'browser'
    ? webPlayer.active
    : !!nowPlaying.value.find((x) => x.id === p.id && (x.playing || x.paused))
}
function playerNow(p) {
  if (p.kind === 'browser') {
    return webPlayer.active
      ? { title: webPlayer.title, sub: playCtx.subtitle } : null
  }
  const n = nowPlaying.value.find((x) => x.id === p.id)
  if (!n || !(n.playing || n.title)) return null
  return { title: n.title || playCtx.title, sub: n.name }
}
async function cardPlay(p) {
  try {
    if (isActiveOn(p)) {
      if (p.kind === 'browser') togglePlay()
      else if (isPausedOn(p)) await resumeOn(p.id)
      else await pauseOn(p.id)
    } else {
      await switchTo(p.id)
      emit('close')
    }
  } catch (e) {
    window.dispatchEvent(new CustomEvent('va:toast', { detail: String(e.message || e) }))
  }
}
</script>

<template>
  <v-card variant="flat" color="#262626" width="460" class="pa-3">
    <div class="text-h6 px-2 pb-3">{{ t('play.playersTitle') }}</div>
    <div class="d-flex flex-column" style="gap: 10px">
      <div v-for="p in players" :key="p.id" class="pl-card"
           :class="{ 'pl-active': isActiveOn(p) }">
        <div class="pl-icon">
          <v-icon size="22">{{ p.kind === 'browser' ? 'mdi-web' : 'mdi-television' }}</v-icon>
        </div>
        <div class="pl-info">
          <div class="d-flex align-center flex-wrap" style="gap: 8px">
            <span class="pl-name">{{ p.name }}</span>
            <span v-if="p.kind === 'browser'" class="pl-chip">{{ t('play.thisDevice') }}</span>
            <span v-if="isActiveOn(p)" class="pl-chip pl-chip-sel">
              {{ t('play.selectedPlayer') }}
            </span>
          </div>
          <div v-if="playerNow(p)" class="pl-now">
            <span class="text-truncate">{{ playerNow(p).title }}</span>
            <span v-if="playerNow(p).sub" class="text-truncate pl-now-sub">
              {{ playerNow(p).sub }}
            </span>
          </div>
        </div>
        <v-btn icon variant="text" size="small"
               :disabled="!isActiveOn(p) && !playCtx.target"
               @click="cardPlay(p)">
          <v-icon size="22">
            {{ isActiveOn(p)
                 ? (p.kind === 'browser' ? (webPlayer.playing ? 'mdi-pause' : 'mdi-play')
                                         : (isPausedOn(p) ? 'mdi-play' : 'mdi-pause'))
                 : 'mdi-play' }}
          </v-icon>
        </v-btn>
        <v-menu v-if="isActiveOn(p)" :offset="8" location="bottom end">
          <template #activator="{ props }">
            <v-btn v-bind="props" icon variant="text" size="small">
              <v-icon size="18">mdi-dots-vertical</v-icon>
            </v-btn>
          </template>
          <v-list density="compact" min-width="180" class="py-1">
            <v-list-item :title="t('play.stop')" @click="stopOn(p.id); emit('close')">
              <template #prepend><v-icon size="18">mdi-stop</v-icon></template>
            </v-list-item>
          </v-list>
        </v-menu>
      </div>
      <div v-if="!players.length" class="text-body-2 px-2 py-1">{{ t('play.noPlayers') }}</div>
    </div>
  </v-card>
</template>

<style scoped>
.pl-card {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.03);
}
.pl-active { border-color: rgba(3, 169, 244, 0.7); background: rgba(3, 169, 244, 0.07); }
.pl-icon {
  width: 40px;
  height: 40px;
  flex: none;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.08);
  display: flex;
  align-items: center;
  justify-content: center;
}
.pl-info { flex: 1; min-width: 0; }
.pl-name { font-size: 14.5px; font-weight: 600; }
.pl-chip {
  font-size: 10.5px;
  color: #cfcfcf;
  background: rgba(255, 255, 255, 0.12);
  border-radius: 6px;
  padding: 2px 8px;
}
.pl-chip-sel { color: #b8e2ff; background: rgba(3, 169, 244, 0.25); }
.pl-now { display: flex; flex-direction: column; font-size: 12px; color: #b0b0b0; min-width: 0; }
.pl-now-sub { color: #8a8a8a; }
</style>
