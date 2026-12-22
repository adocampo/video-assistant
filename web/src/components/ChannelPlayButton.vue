<script setup>
// "Play channel" button with the usual screen split: with a group chosen the
// main button goes to the primary (+N) and the chevron lets you pick; without
// a group, the menu asks for the screen every time. Used by the channel detail
// and the full-screen airing detail.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { players, refreshPlayers, playOn, playerIcon, groupInfo, playCtx, defaultPlayer } from '../lib/players'
import { destinosDisponibles } from '../lib/destinos'

const props = defineProps({
  srcId: [String, Number],
  channelId: [String, Number],
  channelName: String,
  subtitle: String,   // e.g. the program on now
  thumb: String,
})
const emit = defineEmits(['played'])

const { t } = useI18n()
const playing = ref(false)
const playMsg = ref('')

// the central filter (§V4.2): live TV carries no DRM knowledge, so every
// destination stays selectable and the backend keeps the last word
const destinos = computed(() => destinosDisponibles(players.value, null))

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
const mainPlayer = computed(() =>
  players.value.find((x) => x.id === playCtx.playerId) || defaultPlayer())

async function playOnPlayer(p) {
  playing.value = true
  playMsg.value = ''
  try {
    const r = await playOn(p.id,
      { kind: 'darr', src_id: props.srcId, channel_id: props.channelId },
      '', '', { title: props.channelName, subtitle: props.subtitle || '',
                thumb: props.thumb || '' })
    window.dispatchEvent(new CustomEvent('vass:toast', {
      detail: t('play.started', { title: r.title, player: r.player }),
    }))
    emit('played')
  } catch (e) {
    playMsg.value = e.message || String(e)
  } finally {
    playing.value = false
  }
}
refreshPlayers()
</script>

<template>
  <div class="play-bar">
    <template v-if="players.length">
      <div v-if="groupTarget" class="split-btn">
        <v-btn color="primary" variant="flat" :loading="playing"
               height="40" class="split-main"
               @click="playOnPlayer(groupTarget.primary)">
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
                         @click="d.ok && playOnPlayer(d.p)">
              <v-list-item-title>{{ d.p.name }}</v-list-item-title>
              <v-list-item-subtitle>{{ d.p.profile }}</v-list-item-subtitle>
            </v-list-item>
          </v-list>
        </v-menu>
      </div>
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
                       @click="d.ok && playOnPlayer(d.p)">
            <v-list-item-title>{{ d.p.name }}</v-list-item-title>
            <v-list-item-subtitle>{{ d.p.profile }}</v-list-item-subtitle>
          </v-list-item>
        </v-list>
      </v-menu>
    </template>
    <span v-else class="text-caption text-medium-emphasis">
      {{ t('play.noPlayers') }}
    </span>
    <span v-if="playMsg" class="text-body-2 play-msg">{{ playMsg }}</span>
  </div>
</template>

<style scoped>
.play-bar { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
/* MA-style split button: play + chevron stuck together, one single block */
.split-btn { display: inline-flex; align-items: center; height: 40px; }
.split-btn .v-btn { border-radius: 0; min-width: 0; }
.split-btn .split-main { border-radius: 8px 0 0 8px; }
.split-btn .split-chev {
  border-radius: 0 8px 8px 0;
  border-left: 1px solid rgba(0, 0, 0, 0.28);
  width: 40px;
}
.play-msg { color: #8fd19e; }
</style>
