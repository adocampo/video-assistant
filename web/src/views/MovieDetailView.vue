<script setup>
// Ficha de película a pantalla completa (ruta /movie/:libId/:ratingKey).
// Reusa ItemDetailDialog en modo página: misma carga, mismos controles de
// reproducción, mismo aviso de reanudar y el mismo marcar-visto. Cerrar es
// volver por donde se vino.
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
