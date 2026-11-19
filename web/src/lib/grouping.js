// Agrupación estilo Music Assistant: quién manda sobre quién. Compartida entre
// la hoja «Reproductores» (icono 👥 por tarjeta) y la hoja de grupo de la
// barra (icono de grupo junto al volumen).
import { ref } from 'vue'
import { i18n } from '../i18n'
import {
  players, nowPlaying, playCtx, switchTo, setActivePlayer,
  createPlayer, updatePlayer, removePlayer, refreshNow,
} from './players'
import { webPlayer } from './webplayer'

export function isActiveOn(p) {
  return p.kind === 'browser'
    ? webPlayer.active
    : !!nowPlaying.value.find((x) => x.id === p.id && (x.playing || x.paused))
}

// el grupo "de" un reproductor: él mismo si ya es grupo, o el grupo builtin
// por nombre que creemos para él (así el líder queda siempre dentro, como MA)
export function groupOf(p) {
  if (p.kind === 'group') return p
  const name = i18n.global.t('play.groupOf', { name: p.name })
  return players.value.find((g) => g.kind === 'group'
    && g.name === name) || null
}

// miembros efectivos: un líder no-grupo siempre está en su propio grupo
export function memberIds(p) {
  const g = groupOf(p)
  if (!g) return [p.id]
  const ids = g.members || []
  return p.kind === 'group' ? ids : [...new Set([p.id, ...ids])]
}

export function useGrouping() {
  const busy = ref(false)

  async function toggleMember(leader, m, on) {
    if (busy.value) return
    if (!on && leader.kind !== 'group' && m.id === leader.id) return  // el líder no se va de su grupo
    if (on && m.kind === 'group') return   // un grupo no entra en otro grupo
    busy.value = true
    try {
      let g = groupOf(leader)
      const ids = memberIds(leader).slice()
      if (on && !ids.includes(m.id)) ids.push(m.id)
      if (!on) ids.splice(ids.indexOf(m.id), 1)
      if (!g) {
        // el primer marcado crea el grupo; el líder siempre entra primero
        g = await createPlayer({ name: i18n.global.t('play.groupOf', { name: leader.name }),
                                 kind: 'group', members: ids })
        // la barra pasa a mandar sobre el grupo recién nacido (como en MA):
        // si sonaba algo en el líder, se relanza en todos los miembros
        if (playCtx.target && isActiveOn(leader)) await switchTo(g.id)
        else setActivePlayer(g.id)
      } else if (!ids.length) {
        await removePlayer(g.id)   // sin miembros el grupo se disuelve (como MA)
        if (playCtx.playerId === g.id) {
          // la barra vuelve al líder; si el líder era el propio grupo, al Web
          const fb = leader.kind !== 'group' ? leader
            : players.value.find((p) => p.kind === 'browser')
          if (fb) setActivePlayer(fb.id)
        }
      } else {
        g = await updatePlayer(g.id, { members: ids })
      }
      // reflejar en la entrada viva para que la barra no espere al sondeo
      const live = nowPlaying.value.find((x) => x.id === (g?.id))
      if (live) live.members = ids
      refreshNow()
    } catch (e) {
      window.dispatchEvent(new CustomEvent('va:toast', { detail: String(e.message || e) }))
    } finally { busy.value = false }
  }

  // los grupos nunca son candidatos: solo pantallas y la pestaña Web
  const isMember = (p, m) => m.kind !== 'group' && memberIds(p).includes(m.id)
  const memberList = (p) => players.value.filter((m) => isMember(p, m))
  const otherList = (p) => players.value.filter((m) => m.kind !== 'group' && !isMember(p, m))

  return { busy, toggleMember, isMember, memberList, otherList }
}
