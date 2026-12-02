// Tareas en segundo plano (preparar subtítulos, enviar a pantalla, refrescar
// librerías…): la barra encima del avatar las enseña desde cualquier sección,
// así que cerrar la ficha o cambiar de vista no deja al usuario a ciegas.
// La tarea la vive quien la lanza (su bucle async sigue corriendo aunque el
// componente que la empezó se desmonte); este store solo es el escaparate.
import { computed, ref } from 'vue'

// [{ id, label, pct }] — pct null = spinner indeterminado; con pct, porcentaje
const tasks = ref([])

export function startTask(id, label, pct = null) {
  const cur = tasks.value.find((t) => t.id === id)
  if (cur) { cur.label = label; cur.pct = pct }
  else tasks.value.push({ id, label, pct })
}

export function updateTask(id, { label, pct } = {}) {
  const cur = tasks.value.find((t) => t.id === id)
  if (!cur) return
  if (label != null) cur.label = label
  if (pct != null) cur.pct = pct
}

export function endTask(id) {
  tasks.value = tasks.value.filter((t) => t.id !== id)
}

// la barra pinta la primera tarea viva (lo demás puede esperar su turno)
export const currentTask = computed(() => tasks.value[0] || null)
