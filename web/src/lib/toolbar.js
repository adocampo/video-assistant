import { ref } from 'vue'

// Acción opcional del toolbar: { icon, title, onClick }
// La vista que la necesite la registra al montar y la limpia al desmontar.
export const toolbarAction = ref(null)

// Menú de tres puntos del toolbar: { items: [{ icon, label, onClick, checked }] }
export const toolbarMenu = ref(null)

// Subtítulo dinámico del toolbar (p. ej. la miga de pan del explorador)
export const toolbarCrumb = ref('')
