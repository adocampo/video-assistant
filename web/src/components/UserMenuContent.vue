<script setup>
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { LogOut, Settings, SquarePen } from 'lucide-vue-next'
import UserAvatar from './UserAvatar.vue'

defineProps({ me: Object })
const emit = defineEmits(['close-menu', 'edit-menu'])
const { t } = useI18n()
const router = useRouter()

function goProfile() {
  router.push('/profile')
  emit('close-menu')
}
function goEdit() {
  emit('edit-menu')
  emit('close-menu')
}
</script>

<template>
  <div class="vass-user-menu">
    <div class="um-header">
      <UserAvatar :user="me" :size="40" />
      <div style="min-width: 0">
        <div class="um-name text-truncate">{{ me?.display_name || me?.username }}</div>
        <div class="um-sub text-truncate">{{ me?.username }}</div>
      </div>
    </div>
    <div class="um-divider" />
    <div class="um-item" @click="goProfile">
      <Settings :size="18" />
      <span>{{ t('menu.profile') }}</span>
    </div>
    <div class="um-item" @click="goEdit">
      <SquarePen :size="18" />
      <span>{{ t('menu.editMenu') }}</span>
    </div>
    <div class="um-divider" />
    <div class="um-item" @click="emit('logout')">
      <LogOut :size="18" />
      <span>{{ t('common.logout') }}</span>
    </div>
  </div>
</template>

<style scoped>
/* Menú de usuario estilo MA, versión compacta */
.vass-user-menu {
  background: rgb(var(--v-theme-surface));
  border: 1px solid rgba(var(--v-theme-on-surface), 0.15);
  border-radius: 8px;
  min-width: 220px;
  padding: 3px 0;
}
.um-header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px 12px 8px;
}
.um-name {
  font-size: 14px;
  font-weight: 600;
  line-height: 1.3;
}
.um-sub {
  font-size: 12px;
  color: rgba(var(--v-theme-on-surface), 0.62);
  line-height: 1.3;
}
.um-divider {
  height: 1px;
  background: rgba(var(--v-theme-on-surface), 0.15);
  margin: 3px 0;
}
.um-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px 12px;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}
.um-item:hover {
  background: #ffffff1f;
}
.um-item svg {
  flex: none;
}
</style>
