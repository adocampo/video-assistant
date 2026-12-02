<script setup>
// Hoja «Miembros del grupo» del icono de grupo de la barra (estilo MA).
// El primario es el reproductor que la barra controla; lo demás son miembros
// efímeros (viven en playCtx, no crean entidades). Si el primario es un grupo
// creado en Ajustes, lo que se edita son sus miembros persistentes.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  players, playCtx, playerIcon, setGroup, setActivePlayer, updatePlayer,
} from '../lib/players'

const props = defineProps({ primary: { type: Object, default: null } })
const { t } = useI18n()

// si controlamos un grupo entidad, editamos su config (persistente)
const entity = computed(() =>
  players.value.find((p) => p.id === props.primary?.id && p.kind === 'group') || null)

const checkedIds = computed(() => {
  if (entity.value) return entity.value.members || []
  if (props.primary?.id === playCtx.playerId)
    return [playCtx.playerId, ...(playCtx.group || [])].filter((x) => x != null)
  return props.primary ? [props.primary.id] : []
})
const memberList = computed(() =>
  players.value.filter((m) => m.kind !== 'group' && checkedIds.value.includes(m.id)))
const otherList = computed(() =>
  players.value.filter((m) => m.kind !== 'group' && !checkedIds.value.includes(m.id)))

async function toggle(m, on) {
  const pid = props.primary?.id
  if (!pid || !m) return
  if (entity.value) {
    const ids = checkedIds.value.slice()
    if (on) ids.push(m.id); else ids.splice(ids.indexOf(m.id), 1)
    if (!ids.length) return          // un grupo entidad necesita un miembro
    await updatePlayer(entity.value.id, { members: ids }).catch((e) =>
      window.dispatchEvent(new CustomEvent('vass:toast', { detail: String(e.message || e) })))
    return
  }
  if (on && pid !== playCtx.playerId) setActivePlayer(pid)  // adopción del primario
  const ids = new Set(checkedIds.value)
  if (on) ids.add(m.id); else ids.delete(m.id)
  ids.delete(pid)                    // el primario nunca va en los efímeros
  setGroup([...ids])
}
</script>

<template>
  <v-card v-if="primary" variant="flat" color="#262626" width="380" class="pa-3 vass-popup">
    <div class="text-h6">{{ t('play.groupMembers') }}</div>
    <div class="text-caption text-medium-emphasis pb-1">
      {{ primary.name }}<template v-if="checkedIds.length > 1">
        +{{ checkedIds.length - 1 }}</template>
    </div>
    <div class="pl-gsec">
      <v-icon size="16">mdi-television-classic</v-icon>
      <span>{{ t('play.groupMembersOf') }}</span>
    </div>
    <label v-for="m in memberList" :key="m.id" class="pl-grow">
      <v-checkbox-btn :model-value="true" color="primary" density="compact" hide-details
                      :disabled="m.id === primary.id"
                      @update:model-value="toggle(m, false)" />
      <v-icon size="16">{{ playerIcon(m) }}</v-icon>
      <span class="text-truncate">{{ m.name }}</span>
      <span v-if="m.id === primary.id" class="pl-prim">{{ t('play.groupPrimary') }}</span>
    </label>
    <div class="pl-gsec">
      <v-icon size="16">mdi-television</v-icon>
      <span>{{ t('play.groupOthers') }}</span>
    </div>
    <label v-for="m in otherList" :key="m.id" class="pl-grow">
      <v-checkbox-btn :model-value="false" color="primary" density="compact" hide-details
                      @update:model-value="toggle(m, true)" />
      <v-icon size="16">{{ playerIcon(m) }}</v-icon>
      <span class="text-truncate">{{ m.name }}</span>
    </label>
  </v-card>
</template>

<style scoped>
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
.pl-prim {
  font-size: 10px; color: #b8e2ff; background: rgba(3, 169, 244, 0.22);
  border-radius: 5px; padding: 1px 7px; margin-left: auto;
}
</style>
