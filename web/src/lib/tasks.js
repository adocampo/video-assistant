// Tareas en segundo plano (preparar subtítulos, enviar a pantalla, refrescar
// librerías…): la barra encima del avatar las enseña desde cualquier sección,
// así que cerrar la ficha o cambiar de vista no deja al usuario a ciegas.
// La tarea la vive quien la lanza (su bucle async sigue corriendo aunque el
// componente que la empezó se desmonte); este store solo es el escaparate.
import { computed, ref } from 'vue'

// [{ id, label, pct }] — pct null = spinner indeterminado; con pct, porcentaje
const tasks = ref([])
// tareas que el usuario pidió cancelar: el bucle que las vive lo comprueba
// en cada vuelta (el diálogo que las lanzó puede ya no existir)
const cancelled = new Set()

export function startTask(id, label, pct = null) {
  cancelled.delete(id)
  const cur = tasks.value.find((t) => t.id === id)
  if (cur) { cur.label = label; cur.pct = pct }
  else tasks.value.push({ id, label, pct })
}

export function taskOf(id) { return tasks.value.find((t) => t.id === id) || null }

export function cancelTask(id) { cancelled.add(id) }
export function isCancelled(id) { return cancelled.has(id) }

export function updateTask(id, { label, pct } = {}) {
  const cur = tasks.value.find((t) => t.id === id)
  if (!cur) return
  if (label != null) cur.label = label
  if (pct != null) cur.pct = pct
}

export function endTask(id) {
  cancelled.delete(id)
  tasks.value = tasks.value.filter((t) => t.id !== id)
}

// Un solo bucle vivo por id: si el usuario reabre la ficha y vuelve a darle a
// play mientras la preparación sigue corriendo (su bucle vive en el cierre de
// la instancia vieja, no en el DOM), el segundo llamador espera al MISMO
// resultado en vez de lanzar una extracción y un envío paralelos.
const runners = new Map()
export function sharedRun(id, fn) {
  if (runners.has(id)) return runners.get(id)
  const p = (async () => {
    try { return await fn() } finally { runners.delete(id) }
  })()
  runners.set(id, p)
  return p
}

// la barra pinta la primera tarea viva (lo demás puede esperar su turno)
export const currentTask = computed(() => tasks.value[0] || null)
