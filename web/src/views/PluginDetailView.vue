<script setup>
// Full-screen detail page for a plugin item (route /plugin-ficha/…), the
// equivalent of /movie/… for when the global movieDetail setting is not
// 'popup'. Since the route can be opened from scratch (F5, pasting the link),
// it doesn't depend on the grid item: the ref travels in the query and the
// provider's detail() brings the whole detail. Closing means going back the
// way you came.
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'

const route = useRoute()
const router = useRouter()
const target = computed(() => ({
  pluginId: String(route.params.pluginId || ''),
  provider: String(route.params.provider || ''),
  ref: String(route.query.ref || ''),
}))
</script>

<template>
  <PluginDetailDialog :open="true" page :ref-str="target.ref"
                      :provider="target.provider" :plugin-id="target.pluginId"
                      @update:open="router.back()" />
</template>
