<script setup>
// Section card for settings: the "Video sources" look (#232323 background,
// title with a color badge). Views put v-list-items or loose rows in the
// default slot; header buttons go in #actions.
// NOTE: the header is its own div on purpose — Vuetify's v-card-title brings
// white-space:nowrap + overflow:hidden and clips vertically as soon as you
// put two lines (title + description) or a slightly tall avatar.
defineProps({
  icon: String,
  color: { type: String, default: '#2979ff' },
  title: String,
  desc: String,
})
</script>

<template>
  <v-card class="vass-card" variant="flat">
    <div class="sec-head">
      <v-avatar :color="color" rounded="lg" size="36" style="flex: none">
        <v-icon color="white" size="20">{{ icon }}</v-icon>
      </v-avatar>
      <div style="min-width: 0; flex: 1 1 220px">
        <div class="text-subtitle-1">{{ title }}</div>
        <div v-if="desc" class="text-caption text-medium-emphasis">{{ desc }}</div>
      </div>
      <slot name="actions" />
    </div>
    <v-card-text>
      <slot />
    </v-card-text>
  </v-card>
</template>

<style scoped>
/* the head wraps (owner, 2-ene, photo: «en modo móvil se ve como el culo
   la descripción»): with a chip and a button in #actions, a phone's width
   squeezed the title column to a few letters per line — «Disney+: movi es
   and serie s…». With a floor of 220px for the text, the actions drop to
   their own line instead of crushing it; on desktop nothing moves. */
.sec-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding: 16px 24px 4px;
}
</style>
