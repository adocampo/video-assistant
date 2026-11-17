<script setup>
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'

defineProps({ me: Object })
const emit = defineEmits(['lang', 'logout', 'close-menu'])
const { t, locale } = useI18n()
const router = useRouter()

function goProfile() {
  router.push('/profile')
  emit('close-menu')
}
</script>

<template>
  <v-list density="compact" min-width="230">
    <v-list-item>
      <template #prepend>
        <v-avatar size="40" color="primary" rounded="lg"
                  :image="me?.avatar_url || undefined">
          <v-icon v-if="!me?.avatar_url" size="24">mdi-account</v-icon>
        </v-avatar>
      </template>
      <v-list-item-title class="font-weight-medium">
        {{ me?.display_name || me?.username }}
      </v-list-item-title>
      <v-list-item-subtitle>{{ me?.username }}</v-list-item-subtitle>
    </v-list-item>
    <v-divider class="my-1" />
    <v-list-item prepend-icon="mdi-account-cog-outline" :title="t('menu.profile')"
                 @click="goProfile" />
    <v-list-item prepend-icon="mdi-translate"
                 :title="locale === 'en' ? 'Español' : 'English'"
                 @click="emit('lang')" />
    <v-divider class="my-1" />
    <v-list-item prepend-icon="mdi-logout" :title="t('common.logout')"
                 @click="emit('logout')" />
  </v-list>
</template>
