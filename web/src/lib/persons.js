// Cast faces → person cards. A cast entry already carries tmdb_person_id
// when its card was resolved against TMDB (the credits ride the match);
// the rest ask the server once per name — the answer only arrives when TMDB
// is sure who they are, so a doubtful name stays a plain, unclickable face.
// The cache is module-level: the same actor across a hundred cards is one
// question, ever.
import { reactive } from 'vue'
import { api } from './api'

const ids = reactive({})   // name → person id (null = asked, nobody sure)
const asked = new Set()

export function resolveCast(names, hint = '') {
  const todo = [...new Set(names)].filter((n) => n && !(n in ids) && !asked.has(n))
  if (!todo.length) return
  todo.forEach((n) => asked.add(n))
  api.post('/api/person/resolve', { names: todo, hint })
    .then((r) => { for (const [n, id] of Object.entries(r || {})) ids[n] = id ?? null })
    // a failed ask isn't an answer: forget it was asked and let the next
    // card that shows this face try again
    .catch(() => { todo.forEach((n) => asked.delete(n)) })
}

export function personIdOf(entry) {
  return entry?.tmdb_person_id || ids[entry?.name] || null
}
