<script setup>
// Hoja «Reproductores» de la barra: lista con el estado de cada uno y cambio
// de destino. Vive dentro de los v-menus anclados al icono del reproductor.
// Cada tarjeta lleva además el editor de agrupación estilo Music Assistant:
// marcar casillas convierte al reproductor en líder de un grupo (se crea si
// no existía) y propagar play/pausa/volumen a varios a la vez.
import { ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  players, nowPlaying, stopOn, switchTo, playCtx, pauseOn, resumeOn,
  playerIcon, createPlayer, updatePlayer, removePlayer, refreshNow,
  setActivePlayer,
} from '../lib/players'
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
    toast(String(e.message || e))
  }
}
function toast(text) {
  window.dispatchEvent(new CustomEvent('va:toast', { detail: text }))
}

// --- agrupación (estilo MA) ---
// id del reproductor cuyo editor de miembros está abierto; al abrir la hoja
// arranca en el reproductor activo (en MA el chip abre directo «Miembros»)
const groupEdit = ref(null)
const busy = ref(false)
onMounted(() => {
  const act = players.value.find((p) => isActiveOn(p))
    || players.value.find((p) => p.id === playCtx.playerId)
    || players.value.find((p) => p.kind === 'browser')
    || players.value[0]
  if (act) groupEdit.value = act.id
})

// el grupo "de" un reproductor: él mismo si ya es grupo, o el grupo builtin
// por nombre que creemos para él (así el líder queda siempre dentro, como MA)
function groupOf(p) {
  if (p.kind === 'group') return p
  return players.value.find((g) => g.kind === 'group'
    && g.name === t('play.groupOf', { name: p.name })) || null
}
// miembros efectivos: un líder no-grupo siempre está en su propio grupo
function memberIds(p) {
  const g = groupOf(p)
  if (!g) return [p.id]
  const ids = g.members || []
  return p.kind === 'group' ? ids : [...new Set([p.id, ...ids])]
}
async function toggleGroupEdit(p) {
  if (groupEdit.value === p.id) { groupEdit.value = null; return }
  groupEdit.value = p.id
}
async function toggleMember(leader, m, on) {
  if (busy.value) return
  if (!on && leader.kind !== 'group' && m.id === leader.id) return  // el líder no se va de su grupo
  if (on && m.kind === 'group') return   // un grupo no entra en otro grupo
  busy.value = true
  try {
    let g = groupOf(leader)
    let ids = memberIds(leader).slice()
    if (on && !ids.includes(m.id)) ids.push(m.id)
    if (!on) ids = ids.filter((i) => i !== m.id)
    if (!g) {
      // el primer marcado crea el grupo; el líder siempre entra primero
      g = await createPlayer({ name: t('play.groupOf', { name: leader.name }),
                               kind: 'group', members: ids })
      // la barra pasa a mandar sobre el grupo recién nacido (como en MA):
      // si sonaba algo en el líder, se relanza en todos los miembros
      if (playCtx.target && isActiveOn(leader)) await switchTo(g.id)
      else setActivePlayer(g.id)
    } else if (!ids.length) {
      await removePlayer(g.id)   // sin miembros el grupo se disuelve (como MA)
      if (playCtx.playerId === g.id) setActivePlayer(leader.id)
    } else {
      g = await updatePlayer(g.id, { members: ids })
    }
    // reflejar en la entrada viva para que la barra no espere al sondeo
    const live = nowPlaying.value.find((x) => x.id === (g?.id))
    if (live) live.members = ids
    refreshNow()
  } catch (e) {
    toast(String(e.message || e))
  } finally { busy.value = false }
}
const isMember = (p, m) => memberIds(p).includes(m.id)
// los grupos nunca son candidatos: solo pantallas y la pestaña Web
const memberList = (p) => players.value.filter((m) => m.kind !== 'group' && isMember(p, m))
const otherList = (p) => players.value.filter((m) => m.kind !== 'group' && !isMember(p, m))
</script>

<template>
  <v-card variant="flat" color="#262626" width="460" class="pa-3">
    <div class="text-h6 px-2 pb-3">{{ t('play.playersTitle') }}</div>
    <div class="d-flex flex-column" style="gap: 10px">
      <div v-for="p in players" :key="p.id" class="pl-card"
           :class="{ 'pl-active': isActiveOn(p) }">
        <div class="pl-main">
          <div class="pl-icon">
            <v-icon size="22">{{ playerIcon(p) }}</v-icon>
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
          <v-btn icon variant="text" size="small"
                 :color="groupEdit === p.id ? 'primary' : undefined"
                 :title="t('play.groupMembers')" @click="toggleGroupEdit(p)">
            <v-icon size="20">mdi-account-group-outline</v-icon>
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

        <!-- editor de miembros estilo MA: marcados = grupo, sin marcar = sueltos -->
        <div v-if="groupEdit === p.id" class="pl-group">
          <v-divider />
          <div class="pl-ghead">
            <v-icon size="18">mdi-account-group-plus</v-icon>
            <span>{{ t('play.groupMembers') }} · {{ p.name }}</span>
          </div>
          <div class="pl-gsec">
            <v-icon size="16">mdi-television-classic</v-icon>
            <span>{{ t('play.groupMembersOf') }}</span>
          </div>
          <label v-for="m in memberList(p)" :key="m.id" class="pl-grow">
            <v-checkbox-btn :model-value="true" color="primary" density="compact" hide-details
                            :disabled="busy || m.id === p.id"
                            @update:model-value="toggleMember(p, m, false)" />
            <v-icon size="16">{{ playerIcon(m) }}</v-icon>
            <span class="text-truncate">{{ m.name }}</span>
          </label>
          <div class="pl-gsec">
            <v-icon size="16">mdi-television</v-icon>
            <span>{{ t('play.groupOthers') }}</span>
          </div>
          <label v-for="m in otherList(p)" :key="m.id" class="pl-grow">
            <v-checkbox-btn :model-value="false" color="primary" density="compact" hide-details
                            :disabled="busy"
                            @update:model-value="toggleMember(p, m, true)" />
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
.pl-group { display: flex; flex-direction: column; gap: 2px; padding-top: 6px; }
.pl-ghead {
  display: flex; align-items: center; gap: 8px;
  font-size: 13px; font-weight: 600; color: #e6e6e6; padding: 8px 2px 4px;
}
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
/* el checkbox de Vuetify viene con ancho elástico: sin esto deja el nombre
   pegado a la derecha en vez de pegado a la casilla */
.pl-grow :deep(.v-checkbox-btn) { width: auto; flex: none; margin: 0; }
</style>
