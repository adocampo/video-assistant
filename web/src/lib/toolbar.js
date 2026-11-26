import { ref, shallowRef } from 'vue'

// Acción opcional del toolbar: { icon, title, onClick }
// La vista que la necesite la registra al montar y la limpia al desmontar.
// shallowRef: con ref() normal el objeto se envuelve en un proxy reactivo y
// `toolbarAction.value === miObjeto` nunca es cierto — las guardas de limpieza
// del estilo «solo borro si sigue siendo el mío» no funcionarían jamás.
export const toolbarAction = shallowRef(null)

// Menú de tres puntos del toolbar: { items: [{ icon, label, onClick, checked }] }
// Un item puede tener `children: [...]` → se renderiza como submenú (igual que
// los «Filtrar por género» / «Opciones de ordenación» de MA).
export const toolbarMenu = shallowRef(null)

// Subtítulo dinámico del toolbar (p. ej. la miga de pan del explorador)
export const toolbarCrumb = ref('')

// Título e icono del toolbar que una vista puede secuestrar: la ficha de un
// episodio vive bajo /movie/… (cuyo meta dice «Películas»), pero lo que
// estás viendo es una serie. La vista los fija al conocer el ítem y los
// limpia al desmontar; vacío = lo que diga la ruta.
export const toolbarTitle = ref('')
export const toolbarIcon = ref('')

// Miga de pan navegable del toolbar: [{ title, to }]. Cuando una vista la
// rellena, sustituye al subtítulo simple: cada tramo con `to` es clicable
// (Series → Nombre → Temporada). La vista la fija al cargar y la limpia al irse.
export const crumbs = ref([])
