<script setup>
// Ficha de un item de plugin a pantalla completa (ruta /plugin-ficha/…), el
// equivalente de /movie/… para cuando el ajuste global movieDetail no es
// «popup». Como la ruta puede abrirse de cero (F5, pegar el enlace), no se
// depende del item de la rejilla: la ref viaja en el query y el detail() del
// proveedor trae la ficha entera. Cerrar es volver por donde se vino.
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
