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
  <div class="va-user-menu">
    <div class="um-header">
      <UserAvatar :user="me" :size="44" />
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
/* Menú de usuario estilo MA: filas holgadas, iconos lucide 18, separadores */
.va-user-menu {
  background: #232323;
  border: 1px solid #3d3d3d;
  border-radius: 8px;
  min-width: 240px;
  padding: 6px 0;
}
.um-header {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 10px 14px 12px;
}
.um-name {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.3;
}
.um-sub {
  font-size: 13px;
  color: #a0a0a0;
  line-height: 1.3;
}
.um-divider {
  height: 1px;
  background: #3d3d3d;
  margin: 6px 0;
}
.um-item {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 10px 14px;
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
