import { ref } from 'vue'

// Acción opcional del toolbar: { icon, title, onClick }
// La vista que la necesite la registra al montar y la limpia al desmontar.
export const toolbarAction = ref(null)
