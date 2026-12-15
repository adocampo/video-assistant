<script setup>
// Full-screen movie detail page (route /movie/:libId/:ratingKey).
// Reuses ItemDetailDialog in page mode: same loading, same playback controls,
// same resume prompt and same mark-as-watched. Closing means going back the
// way you came.
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ItemDetailDialog from '../components/ItemDetailDialog.vue'

const route = useRoute()
const router = useRouter()
const target = computed(() => ({
  libId: Number(route.params.libId),
  ratingKey: String(route.params.ratingKey),
}))
function goBack() {
  // back when there's a way back; a link opened from scratch has none and
  // router.back() would strand the tab on about:blank — the movies list it is
  if (window.history.state?.back) router.back()
  else router.push('/movies')
}
</script>

<template>
  <ItemDetailDialog :open="true" page :target="target"
                    @update:open="goBack()" />
</template>
