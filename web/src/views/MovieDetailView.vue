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
</script>

<template>
  <ItemDetailDialog :open="true" page :target="target"
                    @update:open="router.back()" />
</template>
