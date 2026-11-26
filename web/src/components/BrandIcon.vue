<script setup>
// Marcas de las casas de valoración: no son iconos de Material (Vuetify no
// trae mdi-imdb ni mdi-rotten-tomatoes: salía el cajón vacío). SVG en
// currentColor para que hereden el color del chip.
const props = defineProps({ brand: String })
const paths = {
  imdb: 'M0 2h24v20H0V2zm7.6 4.3v11.4h2.5l.1-4.2 2.6 4.2h2.9l-2.9-4.5 '
    + 'c1.5-.4 2.4-1.5 2.4-3.4 0-2.6-1.8-3.5-4.4-3.5H7.6zm2.4 1.9h1.9c1.2 0 '
    + '2 .4 2 1.6s-.8 1.7-2 1.7h-1.9V8.2zM18.5 6.3v11.4h2.4V6.3h-2.4z',
  rt: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zm.9 3.1c1.6-.3 3.2.4 4 1.7-1 '
    + '.6-2 1-3.1 1.2.1-1-.2-2-.9-2.9zm-5 1.5c.6.8 1.6 1.3 2.6 1.4-.1 1 .2 '
    + '2 .9 2.9-1.6.3-3.2-.4-4-1.7.1-.9.3-1.8.5-2.6zm4.1 4.6c-.1-1 .2-2 .9-2.9 '
    + '1 .6 2 1 3.1 1.2-.1 1 .2 2 .9 2.9-1.6.3-3.2-.4-4-1.7.1-.1-.8 0-.8-.5 '
    + 'zm-4.6-.6c1 .6 2 1 3.1 1.2-.1 1 .2 2 .9 2.9-1.6.3-3.2-.4-4-1.7.1-.8 '
    + '.1-1.7 0-2.4z',
  tmdb: 'M1.7 11.3h4.5v10.6H4.7v-8.5H1.7v-2.1zm5.9 0h1.5v10.6H7.6V11.3zm3.1 '
    + '0h2.5c1.5 0 2.5.6 2.5 2.1 0 1-.6 1.7-1.5 2 .9.3 1.4 1 1.4 2 0 1.6-1.1 '
    + '2.5-2.8 2.5h-2.1V11.3zm1.5 1.3v3h.8c.8 0 1.2-.4 1.2-1.2 0-.7-.4-1.1-1.2 '
    + '-1.1h-.8zm0 4.2v3.2h.9c.9 0 1.4-.4 1.4-1.3 0-.8-.5-1.2-1.4-1.2h-.9zm4.6 '
    + '-5.5h3.9c1.6 0 2.6 1 2.6 2.7v5.9h-1.5v-5.8c0-1-.5-1.5-1.4-1.5h-1v7.3h-2 '
    + 'V11.3zm3.4 0h1.5v10.6h-1.5V11.3z',
}
</script>

<template>
  <svg viewBox="0 0 24 24" width="1em" height="1em" fill="currentColor"
       style="display: inline-block; vertical-align: middle">
    <path :d="paths[brand] || ''" />
  </svg>
</template>
