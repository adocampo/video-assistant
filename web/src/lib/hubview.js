import { onUnmounted, ref, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import { toolbarAction } from './toolbar'

// Grid/list toggle of the hubs (Settings, Sources, System…): same toolbar
// button, same persistence and the same guards ("only I clear my action":
// the unmounted runs after the incoming view's setup). The hub should only
// paint according to the returned `view`.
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
