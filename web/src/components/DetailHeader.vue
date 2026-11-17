<script setup>
import { useI18n } from 'vue-i18n'
defineProps({ icon: String, title: String })
const { t } = useI18n()
</script>

<template>
  <div class="d-flex align-center mb-5">
    <v-btn icon="mdi-arrow-left" variant="text" :to="'/settings'"
           :title="t('common.back')" class="mr-2" />
    <v-icon v-if="icon" class="mr-3">{{ icon }}</v-icon>
    <h2 class="text-h5">{{ title }}</h2>
  </div>
</template>
