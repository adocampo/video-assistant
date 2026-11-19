<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
</script>

<template>
  <div>
    <v-card variant="outlined" class="mb-4">
      <v-card-text>
        <div class="text-h6 mb-1">{{ t('discover.welcome') }} 👋</div>
        <div class="text-body-2 text-medium-emphasis">
          {{ t('discover.welcomeText') }}
        </div>
      </v-card-text>
    </v-card>
    <v-card variant="outlined">
      <v-card-title class="d-flex align-center">
        <v-icon class="mr-2" color="primary">mdi-rocket-launch</v-icon>
        {{ t('discover.roadmap') }}
      </v-card-title>
      <v-list density="compact">
        <v-list-item>
          <v-list-item-title class="text-success">✅ {{ t('discover.f0') }}</v-list-item-title>
        </v-list-item>
        <v-list-item>
          <v-list-item-title class="text-success">✅ {{ t('discover.f1') }}</v-list-item-title>
        </v-list-item>
        <v-list-item>
          <v-list-item-title class="text-success">✅ {{ t('discover.f2') }}</v-list-item-title>
        </v-list-item>
        <v-list-item><v-list-item-title>🔜 {{ t('discover.f3') }}</v-list-item-title></v-list-item>
        <v-list-item><v-list-item-title>· {{ t('discover.f4') }}</v-list-item-title></v-list-item>
      </v-list>
    </v-card>
  </div>
</template>
