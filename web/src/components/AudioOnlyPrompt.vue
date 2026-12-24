<script setup>
// Asked once, after the first HA sync that finds audio-only devices: should
// they be players too? The answer can be changed on the Players page.
import { onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../lib/api'
import { refreshPlayers } from '../lib/players'

const { t } = useI18n()
const open = ref(false)
const count = ref(0)
const saving = ref(false)

async function check() {
  const s = await api.get('/api/ha/audio-only').catch(() => null)
  if (!s?.ask) return
  count.value = s.count
  open.value = true
}
async function answer(show) {
  saving.value = true
  try {
    await api.put('/api/ha/audio-only', { show })
    open.value = false
    await refreshPlayers()
    window.dispatchEvent(new CustomEvent('vass:audio-only'))
  } catch (e) {
    window.dispatchEvent(new CustomEvent('vass:toast', { detail: e.message }))
  } finally { saving.value = false }
}
onMounted(() => {
  check()
  window.addEventListener('vass:ha-synced', check)
})
onUnmounted(() => window.removeEventListener('vass:ha-synced', check))
</script>

<template>
  <v-dialog v-model="open" max-width="460">
    <v-card :title="t('players.audioOnly.title')">
      <v-card-text>{{ t('players.audioOnly.text', { n: count }) }}</v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn variant="text" :disabled="saving" @click="answer(false)">
          {{ t('players.audioOnly.keepHidden') }}
        </v-btn>
        <v-btn color="primary" variant="flat" :loading="saving" @click="answer(true)">
          {{ t('players.audioOnly.add') }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
