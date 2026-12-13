// Background tasks (prepare subtitles, send to screen, refresh libraries…):
// the bar above the avatar shows them from any section, so closing the detail
// page or switching views doesn't leave the user in the dark. The task lives
// in whoever launched it (its async loop keeps running even if the component
// that started it unmounts); this store is just the showcase.
import { computed, ref } from 'vue'

// [{ id, label, pct }] — pct null = indeterminate spinner; with pct, percentage
const tasks = ref([])
// tasks the user asked to cancel: the loop that lives them checks on every
// turn (the dialog that launched them may no longer exist)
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

// One single live loop per id: if the user reopens the detail and presses
// play again while the preparation is still running (its loop lives in the
// closure of the old instance, not in the DOM), the second caller waits for
// the SAME result instead of launching a parallel extraction and send.
const runners = new Map()
export function sharedRun(id, fn) {
  if (runners.has(id)) return runners.get(id)
  const p = (async () => {
    try { return await fn() } finally { runners.delete(id) }
  })()
  runners.set(id, p)
  return p
}

// the bar paints the first live task (the rest can wait their turn)
export const currentTask = computed(() => tasks.value[0] || null)
