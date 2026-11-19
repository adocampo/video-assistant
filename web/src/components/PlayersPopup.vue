<script setup>
// Hoja «Reproductores» de la barra: lista con el estado de cada uno, selección
// del reproductor que controla la barra y play/pausa por tarjeta. Los grupos
// entidad (creados en Ajustes) traen editor de miembros persistente; la
// agrupación efímera vive en el icono de grupo de la barra (GroupPopup).
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  players, nowPlaying, stopOn, switchTo, playCtx, pauseOn, resumeOn, playerIcon,
  setActivePlayer, updatePlayer, isActiveOn,
} from '../lib/players'
import { webPlayer, togglePlay } from '../lib/webplayer'

const emit = defineEmits(['close'])
const { t } = useI18n()

function isPausedOn(p) {
  return !!nowPlaying.value.find((x) => x.id === p.id && x.paused)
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
// un clic en la tarjeta (fuera de los botones) selecciona el reproductor que
// la barra va a controlar, sin reproducir nada (como el selector de MA)
function cardSelect(p) {
  setActivePlayer(p.id)
}
const isSelected = (p) => playCtx.playerId === p.id

// --- edición de miembros de un grupo entidad ---
const groupEdit = ref(null)
const busy = ref(false)
async function toggleMember(g, m, on) {
  if (busy.value) return
  busy.value = true
  try {
    const ids = (g.members || []).slice()
    if (on) ids.push(m.id); else ids.splice(ids.indexOf(m.id), 1)
    if (!ids.length) return   // un grupo entidad necesita un miembro
    const upd = await updatePlayer(g.id, { members: ids })
    const live = nowPlaying.value.find((x) => x.id === g.id)
    if (live) live.members = upd.members
  } catch (e) {
    window.dispatchEvent(new CustomEvent('va:toast', { detail: String(e.message || e) }))
  } finally { busy.value = false }
}
const memberList = (g) => players.value.filter((m) => (g.members || []).includes(m.id))
const otherList = (g) => players.value.filter((m) => m.kind !== 'group'
  && !(g.members || []).includes(m.id))
</script>

<template>
  <v-card variant="flat" color="#262626" width="460" class="pa-3 va-popup">
    <div class="text-h6 px-2 pb-3">{{ t('play.playersTitle') }}</div>
    <div class="d-flex flex-column" style="gap: 10px">
      <div v-for="p in players" :key="p.id" class="pl-card"
           :class="{ 'pl-active': isActiveOn(p) || isSelected(p) }"
           @click="cardSelect(p)">
        <div class="pl-main">
          <div class="pl-icon">
            <v-icon size="22">{{ playerIcon(p) }}</v-icon>
          </div>
          <div class="pl-info">
            <div class="d-flex align-center flex-wrap" style="gap: 8px">
              <span class="pl-name">{{ p.name }}</span>
              <span v-if="p.kind === 'browser'" class="pl-chip">{{ t('play.thisDevice') }}</span>
              <span v-if="isSelected(p)" class="pl-chip pl-chip-sel">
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
                 @click.stop="cardPlay(p)">
            <v-icon size="22">
              {{ isActiveOn(p)
                   ? (p.kind === 'browser' ? (webPlayer.playing ? 'mdi-pause' : 'mdi-play')
                                          : (isPausedOn(p) ? 'mdi-play' : 'mdi-pause'))
                   : 'mdi-play' }}
            </v-icon>
          </v-btn>
          <v-btn v-if="p.kind === 'group'" icon variant="text" size="small"
                 :color="groupEdit === p.id ? 'primary' : undefined"
                 :title="t('play.groupMembers')"
                 @click.stop="groupEdit = groupEdit === p.id ? null : p.id">
            <v-icon size="20">mdi-account-group-outline</v-icon>
          </v-btn>
          <v-menu v-if="isActiveOn(p)" :offset="8" location="bottom end">
            <template #activator="{ props }">
              <v-btn v-bind="props" icon variant="text" size="small" @click.stop>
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

        <!-- miembros del grupo entidad: se editan en el servidor -->
        <div v-if="p.kind === 'group' && groupEdit === p.id" class="pl-group"
             @click.stop>
          <v-divider />
          <div class="pl-gsec">
            <v-icon size="16">mdi-television-classic</v-icon>
            <span>{{ t('play.groupMembersOf') }}</span>
          </div>
          <label v-for="m in memberList(p)" :key="m.id" class="pl-grow">
            <v-checkbox-btn :model-value="true" color="primary" density="compact" hide-details
                            :disabled="busy" @update:model-value="toggleMember(p, m, false)" />
            <v-icon size="16">{{ playerIcon(m) }}</v-icon>
            <span class="text-truncate">{{ m.name }}</span>
          </label>
          <div class="pl-gsec">
            <v-icon size="16">mdi-television</v-icon>
            <span>{{ t('play.groupOthers') }}</span>
          </div>
          <label v-for="m in otherList(p)" :key="m.id" class="pl-grow">
            <v-checkbox-btn :model-value="false" color="primary" density="compact" hide-details
                            :disabled="busy" @update:model-value="toggleMember(p, m, true)" />
            <v-icon size="16">{{ playerIcon(m) }}</v-icon>
            <span class="text-truncate">{{ m.name }}</span>
          </label>
        </div>
      </div>
      <div v-if="!players.length" class="text-body-2 px-2 py-1">{{ t('play.noPlayers') }}</div>
    </div>
  </v-card>
</template>

<style scoped>
.pl-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.03);
  cursor: pointer;
}
.pl-main { display: flex; align-items: center; gap: 12px; width: 100%; }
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
.pl-group { display: flex; flex-direction: column; gap: 2px; padding-top: 6px; cursor: default; }
.pl-gsec {
  display: flex; align-items: center; gap: 8px;
  font-size: 11.5px; color: #9a9a9a; padding: 6px 2px 2px;
}
.pl-grow {
  display: flex; align-items: center; gap: 8px;
  font-size: 13px; color: #d6d6d6; padding: 0 2px; cursor: pointer;
  min-height: 30px;
}
.pl-grow .v-icon { flex: none; }
.pl-grow :deep(.v-checkbox-btn) { width: auto; flex: none; margin: 0; }
</style>
