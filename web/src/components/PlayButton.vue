<script setup>
// Play button of the detail pages (dialog and full-screen page): with a
// group on the bar, the main button plays straight to the primary (+N) and
// the chevron picks the screen; without a group, pick the screen on play
// (MA-style). Emits play(player) and that's it: the detail page knows how
// to play.
// `item`: the item about to play, when the caller knows it (a plugin card
// carries `drm` when the provider announced protection). The central filter
// (§V4.2) withholds a destination only when it KNOWS the content is protected
// and the destination cannot take it — the backend stays the authority.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { players, playerIcon, groupInfo, playCtx } from '../lib/players'
import { destinosDisponibles } from '../lib/destinos'

const props = defineProps({ playing: Boolean, item: { type: Object, default: null } })
const emit = defineEmits(['play'])
const { t } = useI18n()

const destinos = computed(() => destinosDisponibles(players.value, props.item))

// why a destination is withheld, in the app's language (the backend's stable
// reason code, never embedded prose)
function reasonOf(d) {
  if (d.ok || !d.code) return ''
  return t(`players.webplayer.reasons.${d.code}`)
}

const groupTarget = computed(() => {
  const { primary } = groupInfo()
  if (!primary) return null
  if (primary.kind === 'group') {
    const n = (primary.members || []).length
    return { primary, label: n > 1 ? `${primary.name} +${n - 1}` : primary.name }
  }
  const extra = (playCtx.group || []).length
  return extra ? { primary, label: `${primary.name} +${extra}` } : null
})
</script>

<template>
  <template v-if="players.length">
    <div v-if="groupTarget" class="split-btn">
      <v-btn color="primary" variant="flat" :loading="playing"
             height="40" class="split-main"
             @click="emit('play', groupTarget.primary)">
        <v-icon size="18" class="mr-1">mdi-play</v-icon>
        {{ groupTarget.label }}
      </v-btn>
      <v-menu :offset="4" location="bottom end">
        <template #activator="{ props: cprops }">
          <v-btn v-bind="cprops" color="primary" variant="flat"
                 height="40" class="split-chev" :loading="playing"
                 icon="mdi-chevron-down" />
        </template>
        <v-list density="compact" min-width="200" class="py-1">
          <v-list-item v-for="d in destinos" :key="d.p.id"
                       :prepend-icon="playerIcon(d.p)"
                       :disabled="!d.ok"
                       :title="d.ok ? '' : reasonOf(d)"
                       @click="d.ok && emit('play', d.p)">
            <v-list-item-title>{{ d.p.name }}</v-list-item-title>
            <v-list-item-subtitle>{{ d.ok ? d.p.profile : reasonOf(d) }}</v-list-item-subtitle>
          </v-list-item>
        </v-list>
      </v-menu>
    </div>
    <!-- no group: pick the screen on play (MA-style) -->
    <v-menu v-else :offset="8" location="bottom start">
      <template #activator="{ props: mprops }">
        <v-btn v-bind="mprops" color="primary" variant="flat"
               prepend-icon="mdi-play" :loading="playing">
          {{ t('play.playOn') }}
        </v-btn>
      </template>
      <v-list density="compact" min-width="200" class="py-1">
        <v-list-item v-for="d in destinos" :key="d.p.id"
                     :prepend-icon="playerIcon(d.p)"
                     :disabled="!d.ok"
                     :title="d.ok ? '' : reasonOf(d)"
                     @click="d.ok && emit('play', d.p)">
          <v-list-item-title>{{ d.p.name }}</v-list-item-title>
          <v-list-item-subtitle>{{ d.ok ? d.p.profile : reasonOf(d) }}</v-list-item-subtitle>
        </v-list-item>
      </v-list>
    </v-menu>
  </template>
  <span v-else class="text-caption text-medium-emphasis">
    {{ t('play.noPlayers') }}
  </span>
</template>

<style scoped>
/* MA-style split button: play + chevron stuck together, one single block */
.split-btn { display: inline-flex; align-items: center; height: 40px; }
.split-btn .v-btn { border-radius: 0; min-width: 0; }
.split-btn .split-main { border-radius: 8px 0 0 8px; }
.split-btn .split-chev {
  border-radius: 0 8px 8px 0;
  border-left: 1px solid rgba(0, 0, 0, 0.28);
  width: 40px;
}
</style>
