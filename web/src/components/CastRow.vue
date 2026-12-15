<script setup>
// Cast with round faces, identical on every detail page (TMDB, Plex, darr):
// each entry {name|tag, role, thumb, tmdb_person_id?}; no photo, silhouette.
// A face whose person is known opens that actor's card (/person/…); a face
// without an id asks once per name (the hint is the title of the card, so
// TMDB can pick the homonym who was in it) and becomes clickable when a
// sure answer arrives. Doubt keeps the photo plain: never a door to the
// wrong actor.
import { computed, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { resolveCast, personIdOf } from '../lib/persons'

const props = defineProps({ cast: Array, hint: String })
const { t } = useI18n()
const router = useRouter()
const list = computed(() => (props.cast || []).slice(0, 12)
  .map((c) => ({ name: c.name || c.tag || '', role: c.role || '',
                 thumb: c.thumb || '', pid: c.tmdb_person_id || null }))
  .filter((c) => c.name))
watch(list, (l) => resolveCast(l.filter((c) => !c.pid).map((c) => c.name),
                               props.hint || ''), { immediate: true })
const idOf = (c) => c.pid || personIdOf(c)
function open(c) {
  const id = idOf(c)
  if (id) router.push(`/person/${id}`)
}
</script>

<template>
  <div v-if="list.length" class="cast-row">
    <div v-for="c in list" :key="c.name" class="cast-person">
      <component :is="idOf(c) ? 'button' : 'div'" class="cast-face"
                 :class="{ link: idOf(c) }" type="button"
                 :title="idOf(c) ? t('person.openFicha', { name: c.name }) : c.name"
                 @click="open(c)">
        <img v-if="c.thumb" :src="c.thumb" loading="lazy" :alt="c.name" />
        <v-icon v-else size="26" color="#4d4d4d">mdi-account</v-icon>
      </component>
      <div class="cast-name text-truncate">{{ c.name }}</div>
      <div v-if="c.role" class="cast-role text-truncate">{{ c.role }}</div>
    </div>
  </div>
</template>

<style scoped>
.cast-row { display: grid; grid-template-columns: repeat(auto-fill, minmax(86px, 1fr)); gap: 14px 10px; }
.cast-person { min-width: 0; text-align: center; }
.cast-face {
  width: 72px; height: 72px; margin: 0 auto; border-radius: 50%;
  overflow: hidden; background: rgb(var(--v-theme-surface));
  display: flex; align-items: center; justify-content: center;
}
.cast-face img { width: 100%; height: 100%; object-fit: cover; display: block; }
/* clickable face: obvious at a glance and under the cursor, so the door
   is discoverable without hunting for it */
.cast-face.link {
  cursor: pointer; border: none; padding: 0;
  outline: 2px solid transparent; outline-offset: 2px;
  transition: outline-color 0.15s, transform 0.15s;
}
.cast-face.link:hover, .cast-face.link:focus-visible {
  outline-color: #03a9f4; transform: scale(1.06);
}
.cast-name { margin-top: 6px; font-size: 12.5px; }
.cast-face.link:hover + .cast-name { color: #03a9f4; }
.cast-role { font-size: 11.5px; color: rgba(var(--v-theme-on-surface), 0.62); }
</style>
