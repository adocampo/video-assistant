<script setup>
// Full-screen detail page for a plugin item (route /plugin-ficha/…), the
// equivalent of /movie/… for when the global movieDetail setting is not
// 'popup'. Since the route can be opened from scratch (F5, pasted the link),
// it doesn't depend on the grid item: the ref travels in the query with the
// row's own fields (title, poster, duration, channel — see lib/pluginficha),
// so even a plugin without detail() gets its card; when the provider has a
// detail(), it fills in the rest over those fields. Closing means going back
// the way you came.
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PluginDetailDialog from '../components/PluginDetailDialog.vue'
import { fichaItem, fichaActions } from '../lib/pluginficha'

const route = useRoute()
const router = useRouter()
const target = computed(() => ({
  pluginId: String(route.params.pluginId || ''),
  provider: String(route.params.provider || ''),
  item: fichaItem(route.query),
  acts: fichaActions(route.query),
}))
function goBack() {
  // the usual arrow: back when there's a way back; a link opened from
  // scratch (pasted, or a tab that landed here directly) has none and
  // router.back() would strand the tab on about:blank — home it is
  if (window.history.state?.back) router.back()
  else router.push('/')
}
</script>

<template>
  <PluginDetailDialog :open="true" page :ref-str="target.item.ref"
                      :item="target.item"
                      :provider="target.provider" :plugin-id="target.pluginId"
                      :section="target.acts?.section" :mutations="target.acts?.mutations"
                      @update:open="goBack()" />
</template>
