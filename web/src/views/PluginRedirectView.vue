<script setup>
// The old Plugins card view is gone (owner, 19-dic: the plugin IS the parent
// — the sidebar entry opens its tabbed view directly and that view is the
// root). /plugins survives only as the door for old links, the palette's
// «Plugins» page included: it lands on the first declared plugin's tabs;
// nothing declares sections (or the list can't be read), home. No card, no
// trace of the old view.
import { onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../lib/api'
import { firstHubPath } from '../lib/pluginhub'

const router = useRouter()
onMounted(async () => {
  const list = await api.get('/api/plugins').catch(() => [])
  router.replace(firstHubPath(list) || '/')
})
</script>

<template>
  <v-progress-linear indeterminate color="primary" />
</template>
