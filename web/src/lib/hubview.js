import { onUnmounted, ref, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import { toolbarAction } from './toolbar'

// Conmutador cuadrícula/lista de los hubs (Ajustes, Fuentes, Sistema…):
// mismo botón del toolbar, misma persistencia y las mismas guardas
// («solo borro mi acción»: el unmounted corre después del setup de la
// vista entrante). La hub solo debe pintar según el `view` devuelto.
export function useHubView(storageKey, defaultView = 'grid') {
  const { t } = useI18n()
  const view = ref(localStorage.getItem(storageKey) || defaultView)
  function toggle() {
    view.value = view.value === 'grid' ? 'list' : 'grid'
    localStorage.setItem(storageKey, view.value)
  }
  let myAction = null
  watchEffect(() => {
    myAction = {
      icon: view.value === 'grid' ? 'mdi-view-list-outline' : 'mdi-view-grid-outline',
      title: view.value === 'grid' ? t('settings.viewList') : t('settings.viewGrid'),
      onClick: toggle,
    }
    toolbarAction.value = myAction
  })
  onUnmounted(() => { if (toolbarAction.value === myAction) toolbarAction.value = null })
  return view
}
