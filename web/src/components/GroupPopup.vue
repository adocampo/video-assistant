<script setup>
// Hoja «Miembros del grupo» de la barra (como la de Music Assistant): el
// icono de grupo la abre directa sobre el reproductor que la barra controla.
import { useI18n } from 'vue-i18n'
import { playerIcon } from '../lib/players'
import { useGrouping } from '../lib/grouping'

defineProps({ leader: { type: Object, default: null } })
const { t } = useI18n()
const { busy, toggleMember, memberList, otherList } = useGrouping()
</script>

<template>
  <v-card v-if="leader" variant="flat" color="#262626" width="380" class="pa-3">
    <div class="text-h6">{{ t('play.groupMembers') }}</div>
    <div class="text-caption text-medium-emphasis pb-1">{{ leader.name }}</div>
    <div class="pl-gsec">
      <v-icon size="16">mdi-television-classic</v-icon>
      <span>{{ t('play.groupMembersOf') }}</span>
    </div>
    <label v-for="m in memberList(leader)" :key="m.id" class="pl-grow">
      <v-checkbox-btn :model-value="true" color="primary" density="compact" hide-details
                      :disabled="busy || m.id === leader.id"
                      @update:model-value="toggleMember(leader, m, false)" />
      <v-icon size="16">{{ playerIcon(m) }}</v-icon>
      <span class="text-truncate">{{ m.name }}</span>
    </label>
    <div class="pl-gsec">
      <v-icon size="16">mdi-television</v-icon>
      <span>{{ t('play.groupOthers') }}</span>
    </div>
    <label v-for="m in otherList(leader)" :key="m.id" class="pl-grow">
      <v-checkbox-btn :model-value="false" color="primary" density="compact" hide-details
                      :disabled="busy"
                      @update:model-value="toggleMember(leader, m, true)" />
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
</style>
